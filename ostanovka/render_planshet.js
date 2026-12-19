const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch(); const p = await b.newPage({viewport:{width:1100,height:1500}});
  const fs=require('fs'); const svg=fs.readFileSync(process.argv[2],'utf8');
  await p.setContent(`<html><head><style>@page{size:550mm 750mm;margin:0}html,body{margin:0}svg{display:block}</style></head><body>${svg}</body></html>`);
  await p.pdf({path:process.argv[3], width:'550mm', height:'750mm', printBackground:true});
  const w=+(process.argv[5]||2200), h=Math.round(w*750/550);
  await p.setViewportSize({width:w,height:h});
  await p.evaluate(([w,h])=>{const s=document.querySelector('svg');s.setAttribute('width',w);s.setAttribute('height',h);},[w,h]);
  await p.screenshot({path:process.argv[4]});
  await b.close();
})();
