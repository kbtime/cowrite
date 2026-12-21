export type SelectionRect={top:number;bottom:number;left:number;right:number}
export function bubblePosition(rects:SelectionRect[],height:number,top:number,bottom:number) {
 const selectionTop=Math.min(...rects.map(r=>r.top)),selectionBottom=Math.max(...rects.map(r=>r.bottom))
 if(selectionTop-height-12>=top)return {top:selectionTop-height-12,docked:false,selectionTop,selectionBottom}
 if(selectionBottom+height+12<=bottom)return {top:selectionBottom+12,docked:false,selectionTop,selectionBottom}
 return {top:Math.max(top,bottom-height),docked:true,selectionTop,selectionBottom}
}
