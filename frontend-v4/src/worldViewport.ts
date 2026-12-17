export type WorldFit={x:number;y:number;width:number;height:number;cx:number;cy:number};
export function fitWorldViewport(w:number,h:number,top=76,bottom=42):WorldFit{
 const usableHeight=Math.max(1,h-top-bottom),usableWidth=Math.max(1,w-16);
 // Equirectangular projection: preserve a 2:1 aspect ratio, fit the whole world.
 const width=Math.min(usableWidth,usableHeight*2),height=width/2;
 const x=(w-width)/2,y=top+(usableHeight-height)/2;
 return {x,y,width,height,cx:x+width/2,cy:y+height/2};
}
export function projectWorld(lon:number,lat:number,fit:WorldFit){return {x:fit.x+(lon+180)/360*fit.width,y:fit.y+(90-lat)/180*fit.height};}
export function clampWorldPan(pan:{x:number;y:number},zoom:number,fit:WorldFit){
 const dx=Math.max(0,(zoom-1)*fit.width/2),dy=Math.max(0,(zoom-1)*fit.height/2);
 return {x:dx===0?0:Math.max(-dx,Math.min(dx,pan.x)),y:dy===0?0:Math.max(-dy,Math.min(dy,pan.y))};
}
