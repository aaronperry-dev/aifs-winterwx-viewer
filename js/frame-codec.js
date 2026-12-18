/* Shared frame validation used by main-thread fallback and dedicated worker. */
(function(root) {
  "use strict";
  function decode(entries, expected) {
    if (!entries["header.json"]) throw Error("missing header.json");
    const header=JSON.parse(new TextDecoder().decode(entries["header.json"]));
    if (header.cycle_id!==expected.id || header.step_h!==expected.step ||
        header.nx!==expected.nx || header.ny!==expected.ny ||
        (expected.schema>=7 && (header.schema_version!==expected.schema || header.algorithm_version!==expected.algorithm)))
      throw Error("forecast header does not match manifest");
    const arrays={}, n=expected.nx*expected.ny;
    const required=["precip_6h_in","snow_6h_in","t2m_c","ptype"];
    if (expected.schema>=7) required.push("ptype_mix","tw2m_c","tw_aloft_max_c","tw_zero_agl_m","thickness_dam","ptype_rain_prob","ptype_snow_prob","ptype_sleet_prob","ptype_frzr_prob");
    for (const name of required) if (!header.fields[name]) throw Error("missing field "+name);
    for (const [name,meta] of Object.entries(header.fields)) {
      if (!["uint8","float32le"].includes(meta.dtype) || meta.file!==name+".bin") throw Error("invalid field declaration");
      const raw=entries[meta.file], bytes=meta.dtype==="uint8"?1:4;
      if (!raw || raw.length!==n*bytes) throw Error("invalid field length: "+name);
      const copy=raw.slice().buffer;
      const arr=meta.dtype==="uint8"?new Uint8Array(copy):new Float32Array(copy);
      const allowNaN=name==="tw_zero_agl_m"||name==="tw_aloft_max_c";
      for(let i=0;i<n;i++){
        const v=arr[i];
        if((!Number.isFinite(v) && !(allowNaN&&Number.isNaN(v))) ||
          (name==="ptype"&&v>4)||(name==="ptype_mix"&&v>1)||
          (name.endsWith("_prob")&&v>100)||
          ((name==="snow_6h_in"||name==="precip_6h_in")&&v<0)) throw Error("invalid value in "+name);
      }
      arrays[name]=arr;
    }
    return {header,arrays};
  }
  const api={decode};
  if (typeof module!=="undefined"&&module.exports) module.exports=api;
  else root.FrameCodec=api;
})(typeof self!=="undefined"?self:globalThis);
