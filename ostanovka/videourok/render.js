const { chromium } = require('playwright');
const D=__dirname, FPS=24;
(async () => {
  const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 1920, height: 1080 } });
  await p.goto('file://' + D + '/urok.html'); await p.waitForFunction('window.READY', null, {timeout: 120000});
  const T = await p.evaluate('TOTAL'); const N = Math.round(T*FPS);
  for (let i=0;i<N;i++){ await p.evaluate(t => renderAt(t), i/FPS); await p.screenshot({ path: `${D}/frames/${String(i).padStart(5,'0')}.jpg`, quality: 88 }); if(i%240===0) console.log(i,'/',N); }
  console.log('done'); await b.close();
})();
