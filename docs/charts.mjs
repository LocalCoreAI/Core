import fs from "node:fs";
import {fileURLToPath} from "node:url";
process.chdir(fileURLToPath(new URL(".",import.meta.url)));
function csv(name){
 const [header,...rows]=fs.readFileSync("data/"+name+".csv","utf8").trim().split(/\r?\n/).map(line=>line.slice(1,-1).split('","'));
 return rows.map(row=>Object.fromEntries(header.map((h,i)=>[h,row[i]])));
}
const data=csv("engine"), lab=csv("core-lab");
const colors=['#858e9e','#a1b4fb','#72e1b8'];
function chart(name,title,caption,groups,series,footer){
 const h=165+groups.length*126;
 const t=(x,y,s,size=17,fill='#f7f8fa',weight=400)=>'<text x="'+x+'" y="'+y+'" font-family="Segoe UI,Arial,sans-serif" font-size="'+size+'" font-weight="'+weight+'" fill="'+fill+'">'+s+'</text>';
 let svg='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1090 '+h+'" width="1090" height="'+h+'" role="img"><title>'+title+'</title><rect width="1090" height="'+h+'" rx="20" fill="#131518"/>'+t(34,46,title,27,'#f6f6f6',600)+t(34,76,caption,16,'#b3bbc5');
 series.forEach(([label,c],i)=>{const x=34+i*310;svg+='<circle cx="'+(x+6)+'" cy="109" r="6" fill="'+c+'"/>'+t(x+22,115,label,16)});
 groups.forEach(([label,unit,values,max],i)=>{
 const y=150+i*126;
 svg+=t(34,y+37,label,19,'#f4f4f4',600)+t(34,y+61,unit,15,'#aab5bf');
 values.forEach((v,j)=>{const w=705*v/max, yy=y+j*(series.length===3?29:40);
 svg+='<rect x="225" y="'+yy+'" width="705" height="18" fill="#262b32" rx="4"/><rect x="225" y="'+yy+'" width="'+w+'" height="18" fill="'+series[j][1]+'" rx="4"/>'+t(946,yy+16,Number(v).toFixed(1),17,series[j][1],600)})
 });
 svg+=t(34,h-22,footer,15,'#aeb9c7')+'</svg>';
 fs.writeFileSync('images/'+name+'.svg',svg)
}
const runs=data.filter(x=>x.i==='16').concat(data[0]);
chart('throughput','Local inference throughput','RX 9070 XT   /   32 GB RAM   /   32K context   /   five repetitions per profile',
 [['Short chat','tokens per second','chat',120],['Agent follow-up','tokens per second','agent',120],['4K prompt','tokens per second','p4',3200],['16K prompt','tokens per second','p16',3200]].map(([a,b,k,m])=>[a,b,runs.map(r=>+r[k]),m]),
 [['Base · poly.13',colors[0]],['Swift · matched settings',colors[1]],['Swift · everyday profile',colors[2]]],
 'Median rates. Decode and prompt processing use separate scales. Higher is faster.');
chart('lab','Core Performance Lab','End-to-end time for two consecutive trials on the everyday Swift profile',
 [['Provider','provider'],['Direct','direct'],['Agent','agent'],['4K retrieval','needle']].map(([a,k])=>[a,'milliseconds',[1,2].map(i=>+lab.find(r=>r.suite===k&&+r.trial===i).elapsed_ms),3400]),
 [['First trial',colors[1]],['Second trial',colors[2]]],
 'Eight successful checks. Lower is faster. Reused context can shorten repeated requests.');
