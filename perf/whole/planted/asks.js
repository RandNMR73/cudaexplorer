// Three answers of 70 ms, a pause and a calculation, each in a function of its own.
const http=require('http');
async function first(u){
  const r = await fetch(u);
  return r.text();
}
async function second(u){
  const r = await fetch(u);
  return r.text();
}
function heavy(){
  let s=0;
  for(let i=0;i<2e8;i++)
    s=s*0.99+i;
  return s;
}
(async()=>{
  const u=`http://127.0.0.1:${process.argv[2]}/wait/70`;
  await first(u); await second(u); await second(u);
  await new Promise(r=>setTimeout(r,50));
  heavy();
})();
