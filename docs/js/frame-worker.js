"use strict";
importScripts("../vendor/fflate.js","frame-codec.js");
self.onmessage=({data})=>{
  try {
    const entries=fflate.unzipSync(new Uint8Array(data.buffer));
    const frame=FrameCodec.decode(entries,data.expected);
    self.postMessage({id:data.id,frame},Object.values(frame.arrays).map(a=>a.buffer));
  } catch (e) { self.postMessage({id:data.id,error:String(e.message||e)}); }
};
