import { chromium } from 'playwright'
const login = await fetch('http://127.0.0.1:8000/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email:'superadmin@flowsmith.local',password:'SA-7728eb341eee817e!Aa1'})})
const {data:{token}}=await login.json()
const b=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true,args:['--no-sandbox']})
const p=await b.newPage({viewport:{width:1500,height:950}})
p.on('pageerror',e=>console.log('PAGEERROR',e.message))
await p.goto('http://127.0.0.1:5173/'); await p.evaluate(t=>localStorage.setItem('mat_token',t),token)
await p.goto('http://127.0.0.1:5173/workflows/wf_cp8x794f'); await p.waitForTimeout(1500)
await p.locator('.react-flow__node',{hasText:'CSV Parser'}).first().dblclick(); await p.waitForTimeout(600)
await p.getByRole('button',{name:/Execute Step/}).first().click()
await p.waitForTimeout(2000)
console.log('EARLY', (await p.locator('.nem-output').innerText()).slice(0,100).replace(/\n/g,' | '))
let seenTerminal=false, terminalState=null
for (let i=0;i<50;i++) {
  await p.waitForTimeout(1000)
  const st=await p.evaluate(()=>{const s=window.__executionStore?.getState?.()||{}; return {id:s.executionId,status:s.status,traceLoading:s.traceLoading,nodes:s.nodeStatuses,trace:(s.trace||[]).length,hasResults:!!s.results}})
  if (!seenTerminal && (st.status==='success'||st.status==='failed')) { seenTerminal=true; terminalState=st; console.log('TERMINAL',JSON.stringify(st)); }
  if (seenTerminal && !st.traceLoading) { console.log('HYDRATED',JSON.stringify(st)); break }
}
await p.waitForTimeout(1000)
console.log('OUT', (await p.locator('.nem-output').innerText()).slice(0,300).replace(/\n/g,' | '))
await p.screenshot({path:'/tmp/opencode/csv-status-final4.png',fullPage:false})
await b.close()
