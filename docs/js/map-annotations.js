/* Shared display units and label geometry for map and PNG; raw grids stay SI. */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.MapAnnotations = factory();
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';
  const HPA_TO_INHG=0.0295299830714, M_TO_FT=3.280839895013123;
  const fixed=v=>Number.isFinite(v)?v.toFixed(1):'—';
  const feet=v=>Number.isFinite(v)?(v*M_TO_FT).toLocaleString('en-US',{minimumFractionDigits:1,maximumFractionDigits:1}):'—';
  const fahrenheit=v=>fixed(v*9/5+32);
  const inHg=v=>fixed(v*HPA_TO_INHG);
  // Never misreport a real light accumulation/rate as zero.
  const amount=v=>!Number.isFinite(v)?'—':v>0&&v<.1?'<0.1':fixed(v);
  const percent=v=>fixed(v)+'%';
  const overlaps=(a,b)=>a.l<b.r&&a.r>b.l&&a.t<b.b&&a.b>b.t;
  class LabelLayout {
    constructor(bounds,blocked=[]) {this.bounds=bounds;this.boxes=blocked.map(b=>({...b}));}
    claim(box,pad=3) {
      const b={l:box.l-pad,r:box.r+pad,t:box.t-pad,b:box.b+pad};
      const v=this.bounds;
      if(b.l<v.l||b.r>v.r||b.t<v.t||b.b>v.b||this.boxes.some(x=>overlaps(b,x)))return false;
      this.boxes.push(b);return true;
    }
  }
  // Liang-Barsky clip in screen space, including segments crossing the view
  // with both original endpoints offscreen.
  function clipSegment(a,b,v) {
    const dx=b[0]-a[0],dy=b[1]-a[1];let low=0,hi=1;
    for(const [p,q] of [[-dx,a[0]-v.l],[dx,v.r-a[0]],[-dy,a[1]-v.t],[dy,v.b-a[1]]]){
      if(p===0){if(q<0)return null;continue;}
      const t=q/p;
      if(p<0){if(t>hi)return null;low=Math.max(low,t);}
      else{if(t<low)return null;hi=Math.min(hi,t);}
    }
    if(hi<=low)return null;
    return [[a[0]+dx*low,a[1]+dy*low],[a[0]+dx*hi,a[1]+dy*hi]];
  }
  const distance=(a,b)=>Math.hypot(b[0]-a[0],b[1]-a[1]);
  function visibleRuns(points,bounds) {
    const result=[];let current=[];
    function flush(){if(current.length>1)result.push(current);current=[];}
    for(let i=1;i<points.length;i++){
      const clipped=clipSegment(points[i-1],points[i],bounds);
      if(!clipped){flush();continue;}
      const [a,b]=clipped;
      if(current.length&&distance(current[current.length-1],a)>.1)flush();
      if(!current.length)current.push(a);
      current.push(b);
    }
    flush();return result;
  }
  function pathLength(pts){return pts.slice(1).reduce((v,b,i)=>v+distance(pts[i],b),0);}
  function pointAt(pts,target){
    let pos=0;
    for(let i=1;i<pts.length;i++){
      const a=pts[i-1],b=pts[i],n=distance(a,b);
      if(n>0&&pos+n>=target){const f=(target-pos)/n;return [a[0]+f*(b[0]-a[0]),a[1]+f*(b[1]-a[1])];}
      pos+=n;
    }
    return pts[pts.length-1];
  }
  // Each group represents one label with alternate locations along the same
  // visible contour. Multiple groups repeat labels on long lines.
  function anchorGroups(pts,spacing=210,minLength=48) {
    const len=pathLength(pts);if(len<minLength)return [];
    const count=Math.max(1,Math.floor(len/spacing));
    return Array.from({length:count},(_,i)=>{
      const center=len*(i+.5)/count;
      return [0,22,-22,45,-45,68,-68,90,-90].map(d=>center+d).filter(t=>t>=10&&t<=len-10).map(t=>pointAt(pts,t));
    });
  }
  return {fixed,feet,fahrenheit,inHg,amount,percent,HPA_TO_INHG,M_TO_FT,LabelLayout,clipSegment,visibleRuns,pathLength,anchorGroups};
});
