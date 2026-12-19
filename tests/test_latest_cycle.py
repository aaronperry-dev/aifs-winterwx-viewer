"""Offline network/retention regressions for the latest-only ingestion policy."""
import datetime as dt
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import fetch_aifs_pipeline_2 as p
from validate_data import LEGACY_BASE, LEGACY_V7, validate_cycle

UTC=dt.timezone.utc
OLD=dt.datetime(2026,12,18,0,tzinfo=UTC)
LATEST=dt.datetime(2026,12,18,12,tzinfo=UTC)
NEXT=LATEST+dt.timedelta(hours=12)


def _write_raw(path,header,arrays):
    """Legacy-format writer (schema <= 7 field names are no longer declared)."""
    import zipfile
    header=dict(header,fields={k:{'file':k+'.bin','dtype':'uint8' if v.dtype==np.uint8 else 'float32le','units':'?'} for k,v in arrays.items()})
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('header.json',json.dumps(header))
        for k,v in arrays.items(): z.writestr(k+'.bin',v.tobytes())


def complete_fixture(docs,run,schema=p.SCHEMA_VERSION):
    """Make all 40 tiny frames with independently valid headers and CRCs."""
    cid=run.strftime('%Y%m%d_%H')+'z'; rev=f'{cid}-v{schema}-test'; directory=docs/'data'/rev
    directory.mkdir(parents=True)
    if schema>=8:
        fields=set(p.FIELDS)
    else:
        fields=LEGACY_BASE | (LEGACY_V7 if schema>=7 else set())
    arrays={k:np.zeros((2,2),dtype=np.uint8 if k in ('ptype','ptype_mix') or k.endswith('_prob') else np.float32) for k in fields}
    algorithm='prior-algorithm-different-hash'
    files={}
    for step in p.STEPS:
        name=f'f{step:03d}.bin.zip'
        header={'cycle_id':cid,'schema_version':schema,'algorithm_version':algorithm,'init_time_utc':run.isoformat(),
                'valid_time_utc':(run+dt.timedelta(hours=step)).isoformat(),'step_h':step,'nx':2,'ny':2}
        (p.write_step if schema>=8 else _write_raw)(directory/name,header,arrays)
        files[str(step)]=f'data/{rev}/{name}'
    entry={'id':cid,'cycle':run.strftime('%H')+'Z','init_time_utc':run.isoformat(),'schema_version':schema,
           'algorithm_version':algorithm,'source_channel':'ecmwf','grid':{'nx':2,'ny':2,'dx':.25,'dy':.25,'lats_desc':True},
           'steps':p.STEPS.copy(),'files':files}
    validate_cycle(entry,docs)
    return entry


class LatestCycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.docs=Path(self.tmp.name);self.client=Mock();self.client.get.return_value=None
        self.path=self.docs/'data/manifest.json';self.path.parent.mkdir(parents=True)

    def manifest(self,*cycles):
        result={'cycles':list(cycles),'updated_utc':'original timestamp'}
        p.atomic_json(self.path,result)
        return result

    def test_current_cached_cycle_no_network_or_manifest_change(self):
        entry=complete_fixture(self.docs,LATEST)
        m=self.manifest(entry); before=self.path.read_bytes()
        with patch.object(p,'generate_cycle') as generate:
            self.assertFalse(p.update_latest(self.client,LATEST+dt.timedelta(hours=5),self.docs,m))
            generate.assert_not_called();self.client.get.assert_not_called()
        self.assertEqual(before,self.path.read_bytes())
        self.assertNotEqual(entry['algorithm_version'],p.ALGORITHM_VERSION)

    def test_direct_generate_guard_skips_same_cycle(self):
        entry=complete_fixture(self.docs,LATEST);m=self.manifest(entry)
        with patch.object(p,'read_step') as read:
            self.assertFalse(p.generate_cycle(self.client,LATEST,'ecmwf',self.docs,m))
            read.assert_not_called();self.client.get.assert_not_called()

    def test_inspect_cache_never_constructs_http_session(self):
        old=complete_fixture(self.docs,OLD);new=complete_fixture(self.docs,LATEST);self.manifest(old,new)
        output=io.StringIO()
        with patch.object(sys,'argv',['fetch','--docs-dir',str(self.docs),'--cached-init']), patch.object(p,'RateLimitedSession') as session, contextlib.redirect_stdout(output):
            p.main();session.assert_not_called()
        self.assertEqual(output.getvalue().strip(),LATEST.isoformat())

    def test_older_schema_cycle_is_rebuilt_once_and_kept_until_then(self):
        entry=complete_fixture(self.docs,LATEST,schema=7);m=self.manifest(entry)
        self.client.get.return_value=SimpleNamespace(status_code=200,text='available')
        with patch.object(p,'generate_cycle',return_value=True) as generate:
            self.assertTrue(p.update_latest(self.client,LATEST,self.docs,m))
            generate.assert_called_once_with(self.client,LATEST,'ecmwf',self.docs,m)
        # Still published (and valid with --allow-legacy) until the rebuild publishes.
        self.assertEqual(m['cycles'],[entry]);validate_cycle(entry,self.docs)

    def test_two_older_schema_cycles_reduce_to_newest_then_rebuild(self):
        old=complete_fixture(self.docs,OLD,schema=4);legacy=complete_fixture(self.docs,LATEST,schema=5)
        m=self.manifest(old,legacy)
        self.client.get.return_value=SimpleNamespace(status_code=200,text='available')
        with patch.object(p,'generate_cycle',side_effect=RuntimeError('mirror down')):
            with self.assertRaises(RuntimeError): p.update_latest(self.client,LATEST,self.docs,m)
        # Fetch failed, but the site still publishes exactly one readable cycle.
        self.assertEqual(json.loads(self.path.read_text())['cycles'],[legacy])
        self.assertFalse((self.docs/old['files']['6']).parent.exists())

    def test_migrate_two_cycles_prune_only_old_and_no_download(self):
        old=complete_fixture(self.docs,OLD,schema=4);latest=complete_fixture(self.docs,LATEST)
        m=self.manifest(old,latest)
        old_dir=(self.docs/old['files']['6']).parent
        latest_dir=(self.docs/latest['files']['6']).parent
        with patch.object(p,'generate_cycle') as generate:
            self.assertFalse(p.update_latest(self.client,LATEST,self.docs,m))
            generate.assert_not_called();self.client.get.assert_not_called()
        self.assertEqual(m['cycles'],[latest]);self.assertFalse(old_dir.exists());self.assertTrue(latest_dir.exists())
        self.assertEqual(json.loads(self.path.read_text())['cycles'],[latest])

    def test_unavailable_newer_cycle_probes_only_its_indexes(self):
        entry=complete_fixture(self.docs,LATEST);m=self.manifest(entry);before=self.path.read_bytes()
        with patch.object(p,'generate_cycle') as generate:
            self.assertFalse(p.update_latest(self.client,NEXT,self.docs,m))
            generate.assert_not_called()
        urls=[call.args[0] for call in self.client.get.call_args_list]
        self.assertEqual(len(urls),len(p.MIRRORS))
        self.assertTrue(all('20261219000000-240h-oper-fc.index' in url for url in urls))
        self.assertEqual(before,self.path.read_bytes())

    def test_new_cycle_generated_once_no_backfill(self):
        old=complete_fixture(self.docs,LATEST);m=self.manifest(old)
        self.client.get.return_value=SimpleNamespace(status_code=200,text='available')
        with patch.object(p,'generate_cycle',return_value=True) as generate:
            self.assertTrue(p.update_latest(self.client,NEXT,self.docs,m))
            generate.assert_called_once_with(self.client,NEXT,'ecmwf',self.docs,m)
        self.client.get.assert_called_once()

    def test_empty_cache_uses_most_recent_available_only(self):
        m=self.manifest()
        self.client.get.side_effect=[None]*len(p.MIRRORS)+[SimpleNamespace(status_code=200,text='available')]
        with patch.object(p,'generate_cycle',return_value=True) as generate:
            self.assertTrue(p.update_latest(self.client,NEXT,self.docs,m))
            generate.assert_called_once_with(self.client,LATEST,'ecmwf',self.docs,m)
        self.assertEqual(self.client.get.call_count,len(p.MIRRORS)+1)

    def test_failed_ingestion_retains_latest_valid_cache(self):
        old=complete_fixture(self.docs,OLD);latest=complete_fixture(self.docs,LATEST);m=self.manifest(old,latest)
        self.client.get.return_value=SimpleNamespace(status_code=200,text='available')
        with patch.object(p,'generate_cycle',side_effect=RuntimeError('download interrupted')):
            with self.assertRaisesRegex(RuntimeError,'interrupted'):
                p.update_latest(self.client,NEXT,self.docs,m)
        self.assertEqual(m['cycles'],[latest]);validate_cycle(latest,self.docs)

    def test_incomplete_cycle_can_be_repaired(self):
        entry=complete_fixture(self.docs,LATEST);old=complete_fixture(self.docs,OLD);m=self.manifest(entry,old)
        (self.docs/entry['files']['240']).unlink()
        self.client.get.return_value=SimpleNamespace(status_code=200,text='available')
        with patch.object(p,'generate_cycle',return_value=True) as generate:
            p.update_latest(self.client,LATEST,self.docs,m)
            generate.assert_called_once_with(self.client,LATEST,'ecmwf',self.docs,m)
        self.assertEqual(m['cycles'],[old])

    def test_publish_replaces_previous_only_after_validated(self):
        old=complete_fixture(self.docs,LATEST);new=complete_fixture(self.docs,NEXT);m=self.manifest(old)
        p.publish_single_cycle(self.docs,m,new)
        self.assertEqual(m['cycles'],[new]);validate_cycle(new,self.docs)
        self.assertFalse((self.docs/old['files']['6']).parent.exists())

    def test_dry_run_no_prune_or_download(self):
        old=complete_fixture(self.docs,OLD);new=complete_fixture(self.docs,LATEST);m=self.manifest(old,new)
        before=self.path.read_bytes();self.client.get.return_value=SimpleNamespace(status_code=200,text='available')
        with patch.object(p,'generate_cycle') as generate:
            self.assertFalse(p.update_latest(self.client,NEXT,self.docs,m,dry_run=True));generate.assert_not_called()
        self.assertEqual(before,self.path.read_bytes());self.assertTrue((self.docs/old['files']['6']).exists())

if __name__=='__main__':unittest.main()
