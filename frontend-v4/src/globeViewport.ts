export type Rotation={lon:number;lat:number};
export type GlobeFit={cx:number;cy:number;radius:number};
type Point={x:number;y:number;z:number};
const radians=Math.PI/180;
export function fitGlobe(w:number,h:number,top=76,bottom=42):GlobeFit{
 const height=Math.max(1,h-top-bottom),radius=Math.max(.5,Math.min(w-24,height-12)/2);
 return {cx:w/2,cy:top+height/2,radius};
}
export function projectGlobe(lon:number,lat:number,rotation:Rotation,fit:GlobeFit):Point{
 const a=(lon-rotation.lon)*radians,b=lat*radians,c=rotation.lat*radians;
 return {x:fit.cx+fit.radius*Math.cos(b)*Math.sin(a),y:fit.cy-fit.radius*(Math.cos(c)*Math.sin(b)-Math.sin(c)*Math.cos(b)*Math.cos(a)),z:Math.sin(c)*Math.sin(b)+Math.cos(c)*Math.cos(b)*Math.cos(a)};
}
export function rotateGlobe(start:Rotation,dx:number,dy:number,radius:number):Rotation{
 const sensitivity=180/(Math.PI*Math.max(1,radius));
 return {lon:((start.lon-dx*sensitivity+180)%360+360)%360-180,lat:Math.max(-89,Math.min(89,start.lat+dy*sensitivity))};
}
const xy=(p:Point)=>p.x.toFixed(2)+' '+p.y.toFixed(2);
function horizon(a:Point,b:Point,fit:GlobeFit):Point{
 const t=a.z/(a.z-b.z),x=a.x+(b.x-a.x)*t-fit.cx,y=a.y+(b.y-a.y)*t-fit.cy,len=Math.hypot(x,y)||1;
 return {x:fit.cx+fit.radius*x/len,y:fit.cy+fit.radius*y/len,z:0};
}
export function globeArcPath(points:number[][],rotation:Rotation,fit:GlobeFit):string{
 const projected=points.map(p=>projectGlobe(p[0],p[1],rotation,fit));let d='';
 for(let i=0;i<projected.length;i++){const p=projected[i],prev=projected[i-1];if(p.z>=0){d+=(prev&&prev.z>=0?'L':prev?'M'+xy(horizon(prev,p,fit))+'L':'M')+xy(p)+' ';}else if(prev?.z>=0)d+='L'+xy(horizon(prev,p,fit))+' ';}
 return d;
}
export function globeRingPath(ring:number[][],rotation:Rotation,fit:GlobeFit):string{
 const points=ring.map(p=>projectGlobe(p[0],p[1],rotation,fit));if(points.length<3)return '';
 const start=points.findIndex(p=>p.z<0);if(start<0)return 'M'+points.map(xy).join('L')+'Z';
 // Clip each visible run at the horizon and close along the nearer limb.
 let d='',run:Point[]=[];
 for(let i=1;i<=points.length;i++){const prev=points[(start+i-1)%points.length],p=points[(start+i)%points.length];if(p.z>=0){if(prev.z<0)run=[horizon(prev,p,fit)];run.push(p);}else if(prev.z>=0&&run.length){run.push(horizon(prev,p,fit));const first=run[0],last=run[run.length-1],a=Math.atan2(first.y-fit.cy,first.x-fit.cx),b=Math.atan2(last.y-fit.cy,last.x-fit.cx),delta=((a-b+3*Math.PI)%(2*Math.PI))-Math.PI;d+='M'+run.map(xy).join('L')+'A'+fit.radius+' '+fit.radius+' 0 0 '+(delta>=0?1:0)+' '+xy(first)+'Z ';run=[];}}
 return d;
}
