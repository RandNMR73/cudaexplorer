// Asks ten questions, one after the other.
const http = require('http');
const ask = () => new Promise((done, bad) => http.get(`http://127.0.0.1:${process.argv[2]}/wait/70`, r => {
  let n = 0;
  r.on('data', b => n += b.length);
  r.on('end', () => done(n));
}).on('error', bad));
(async () => {
  let n = 0;
  for (let i = 0; i < 10; i++) n += await ask();
  console.log(n);
})();
