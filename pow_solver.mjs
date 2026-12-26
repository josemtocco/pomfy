// Porta fiel do PoW do player Byse (pow-CibEWk1s.js)
const Se=512, Et=Se-1, no=2, ro=-1640531535, oo=-2048144777;
const ue=new Int32Array(Se);
function so(t,e=t.length){
  let r=1779033703,n=-1150833019,o=1013904242,s=-1521486534;
  for(let a=0;a<e+8;a++){ if(a<e){ r=r+t[a]|0; r=r<<7|r>>>25; } r=r+n|0; s^=r; s=s<<16|s>>>16; o=o+s|0; n^=o; n=n<<12|n>>>20; r=r+n|0; s^=r; s=s<<8|s>>>24; o=o+s|0; n^=o; n=n<<7|n>>>25; }
  for(let a=0;a<Se;a++){ r=r+n|0; s^=r; s=s<<16|s>>>16; o=o+s|0; n^=o; n=n<<12|n>>>20; r=r+n|0; s^=r; s=s<<8|s>>>24; o=o+s|0; n^=o; n=n<<7|n>>>25; ue[a]=r^o; }
  for(let a=0;a<no;a++) for(let l=0;l<Se;l++){ let h=ue[l]+ue[ue[l]&Et]|0; h=h<<13|h>>>19; h^=Math.imul(ue[l+1&Et],ro); ue[l]=h; r^=h; r=r+n|0; s^=r; s=s<<16|s>>>16; o=o+s|0; n^=o; n=n<<12|n>>>20; r=r+n|0; s^=r; s=s<<8|s>>>24; o=o+s|0; n^=o; n=n<<7|n>>>25; }
  const i=new Uint32Array(8), c=Se/8;
  for(let a=0;a<8;a++){ r=r+n|0; s^=r; s=s<<16|s>>>16; o=o+s|0; n^=o; n=n<<12|n>>>20; r=r+n|0; s^=r; s=s<<8|s>>>24; o=o+s|0; n^=o; n=n<<7|n>>>25; let l=r; const h=a*c; for(let g=0;g<c;g++){ const m=ue[h+g]; l=l+m|0; l=l<<5|l>>>27; l^=Math.imul(m,oo); } i[a]=l^o; }
  return i;
}
function io(t){ let e=0; for(let r=0;r<t.length;r++){ const n=t[r]; if(n===0){ e+=32; continue; } return e+Math.clz32(n); } return e; }
function solve(nonce, diff){
  const s=nonce.length+1, i=new Uint8Array(s+16);
  for(let m=0;m<nonce.length;m++) i[m]=nonce.charCodeAt(m)&255;
  i[s-1]=58;
  for(let a=0;;a++){ const b=String(a); for(let j=0;j<b.length;j++) i[s+j]=b.charCodeAt(j); const v=io(so(i, s+b.length)); if(v>=diff) return b; }
}
const nonce=process.argv[2], diff=parseInt(process.argv[3]||'14',10);
const t0=Date.now(); const sol=solve(nonce,diff); console.log(JSON.stringify({solution:sol, ms:Date.now()-t0}));
