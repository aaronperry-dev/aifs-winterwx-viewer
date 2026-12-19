/* Frame validation + normalization shared by the main thread and the worker.
   Every frame leaves here in schema-8 display units (in, degF, ft, mb, dam),
   so the viewer never branches on schema. Legacy (schema 4-7, SI) archives
   are converted in place; fields they never had are simply absent. */
(function (root) {
  "use strict";
  const CURRENT = 8;
  const REQUIRED8 = ["precip_6h_in", "swe_6h_in", "snow_6h_in", "slr", "t2m_f", "tw2m_f", "tw_aloft_max_f",
    "wbz_ft_agl", "thickness_dam", "ptype", "ptype_mix", "ptype_rain_prob", "ptype_snow_prob",
    "ptype_sleet_prob", "ptype_frzr_prob"];
  const ALLOW_NAN = new Set(["tw_aloft_max_f", "wbz_ft_agl", "tw_zero_agl_m", "tw_aloft_max_c"]);
  const LEGACY_RENAME = { t2m_c: "t2m_f", tw2m_c: "tw2m_f", tw_aloft_max_c: "tw_aloft_max_f", msl_hpa: "msl_mb" };

  function toF(a) { const out = new Float32Array(a.length); for (let i = 0; i < a.length; i++) out[i] = a[i] * 9 / 5 + 32; return out; }

  function normalizeLegacy(arrays) {
    for (const [from, to] of Object.entries(LEGACY_RENAME)) {
      if (!arrays[from]) continue;
      arrays[to] = from.endsWith("_c") ? toF(arrays[from]) : arrays[from];
      delete arrays[from];
    }
    // Legacy height was the LOWEST crossing in metres; not comparable, drop it.
    delete arrays.tw_zero_agl_m;
    return arrays;
  }

  function decode(entries, expected) {
    if (!entries["header.json"]) throw Error("missing header.json");
    const header = JSON.parse(new TextDecoder().decode(entries["header.json"]));
    const schema = expected.schema || 0;
    if (header.cycle_id !== expected.id || header.step_h !== expected.step ||
        header.nx !== expected.nx || header.ny !== expected.ny ||
        (schema >= 7 && (header.schema_version !== schema || header.algorithm_version !== expected.algorithm)))
      throw Error("forecast header does not match manifest");
    const arrays = {}, n = expected.nx * expected.ny;
    const required = schema >= CURRENT ? REQUIRED8 :
      ["precip_6h_in", "snow_6h_in", "t2m_c", "ptype"].concat(schema >= 7 ?
        ["ptype_mix", "tw2m_c", "tw_aloft_max_c", "thickness_dam", "ptype_rain_prob", "ptype_snow_prob", "ptype_sleet_prob", "ptype_frzr_prob"] : []);
    for (const name of required) if (!header.fields[name]) throw Error("missing field " + name);
    for (const [name, meta] of Object.entries(header.fields)) {
      if (!["uint8", "float32le"].includes(meta.dtype) || meta.file !== name + ".bin") throw Error("invalid field declaration");
      const raw = entries[meta.file], bytes = meta.dtype === "uint8" ? 1 : 4;
      if (!raw || raw.length !== n * bytes) throw Error("invalid field length: " + name);
      const copy = raw.slice().buffer;
      const arr = meta.dtype === "uint8" ? new Uint8Array(copy) : new Float32Array(copy);
      const allowNaN = ALLOW_NAN.has(name);
      const accum = name === "snow_6h_in" || name === "precip_6h_in" || name === "swe_6h_in";
      for (let i = 0; i < n; i++) {
        const v = arr[i];
        if ((!Number.isFinite(v) && !(allowNaN && Number.isNaN(v))) ||
          (name === "ptype" && v > 4) || (name === "ptype_mix" && v > 1) ||
          (name.endsWith("_prob") && v > 100) || (accum && v < 0)) throw Error("invalid value in " + name);
      }
      arrays[name] = arr;
    }
    if (schema < CURRENT) normalizeLegacy(arrays);
    return { header, arrays, schema };
  }
  const api = { decode, CURRENT };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.FrameCodec = api;
})(typeof self !== "undefined" ? self : globalThis);
