"""Build region-clipped, simplified local GeoJSON assets (optional maintenance).
Run scripts/topology_to_geojson.js first on the original downloaded files.
The forecast pipeline does not need Shapely or these source datasets.
"""
import argparse,json
from pathlib import Path
from shapely.geometry import shape,box,mapping
from shapely import make_valid

def rounded(v):
    if isinstance(v,float):return round(v,5)
    if isinstance(v,(list,tuple)):return [rounded(i) for i in v]
    if isinstance(v,dict):return {k:rounded(i) for k,i in v.items()}
    return v

def main():
    p=argparse.ArgumentParser();p.add_argument("source",type=Path);p.add_argument("--output",type=Path,default=Path("docs/boundaries"))
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    region=box(-145,10,-45,65)
    sources={'land':'land.geojson','borders':'borders.geojson','statesUs':'statesUs.geojson','counties':'counties.geojson','lakes':'lakes.json','coast':'coast.json','admin1':'admin1.json'}
    for key,file in sources.items():
        x=json.loads((args.source/file).read_text())
        features=x['features'] if x['type']=='FeatureCollection' else [{'geometry':x,'properties':{}}]
        out=[]
        for f in features:
            props=f.get('properties') or {}
            if not f.get('geometry'):continue
            if key=='admin1' and any(str(props.get(k,'')).upper() in ('USA','US','UNITED STATES') for k in ('adm0_a3','ADM0_A3','sr_adm0_a3','SR_ADM0_A3','sov_a3','SOV_A3','iso_a2','ISO_A2','adm0_name','ADM0_NAME')):continue
            g=shape(f['geometry'])
            if not g.intersects(region):continue
            if not g.is_valid:g=make_valid(g)
            g=g.intersection(region).simplify(.007 if key=='counties' else .004,preserve_topology=True)
            if g.is_empty:continue
            # Leaflet supports collections, but PNG exporter handles primitive
            # polygon/line geometries. Flatten geometry collections here.
            def add(geom):
                if geom.geom_type=='GeometryCollection':
                    for part in geom.geoms:add(part)
                elif geom.geom_type in ('Polygon','MultiPolygon','LineString','MultiLineString'):
                    out.append({'type':'Feature','properties':{},'geometry':mapping(geom)})
            add(g)
        target=args.output/(key+'.json')
        target.write_text(json.dumps(rounded({'type':'FeatureCollection','features':out}),separators=(',',':')))
        print(key,len(out),target.stat().st_size)
if __name__=='__main__':main()
