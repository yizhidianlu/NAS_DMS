import test from 'node:test'
import assert from 'node:assert/strict'
import { createBinding } from '../src/ingestBinding.js'
const file = {rel_path:'new.mp4',modified_at:'2026-10-09'}
const current = {id:2,surgery_date:'2026-11-10',name:'synthetic same patient'}
const old = {...current,id:1,surgery_date:'2026-10-09'}
const deferred = () => {let resolve; const promise = new Promise(r => { resolve=r }); return {promise,resolve}}
test('search always includes explicitly chosen date, never file mtime or historical fallback', async()=>{
 const calls=[];const b=createBinding({get:async url=>{calls.push(url);return {items:[],total:0}}},'2026-11-10')
 b.state.query='same patient';await b.pick(file)
 assert.equal(calls.length,1)
 const p=new URL('http://local'+calls[0]).searchParams
 assert.equal(p.get('date_from'),'2026-11-10');assert.equal(p.get('date_to'),'2026-11-10')
 assert.equal(p.get('q'),'same patient');assert.equal(b.state.preview,null)
})
test('old surgery cannot be bound, chosen surgery date is sent in preview and ingest',async()=>{
 const api={get:async()=>({items:[current],total:1}),post:async(_,p)=>({case_id:p.case_id})}
 const b=createBinding(api,'2026-11-10');await b.pick(file);await b.bind(old);assert.equal(b.payload(),null)
 await b.bind(current);assert.deepEqual(b.payload(),{case_id:2,rel_path:'new.mp4',expected_surgery_date:'2026-11-10'})
 b.state.date='2026-10-09';assert.equal(b.payload(),null)
})
test('late search cannot replace results after selecting another date',async()=>{
 const a=deferred(),z=deferred();let i=0
 const b=createBinding({get:()=> (++i===1?a.promise:z.promise)},'2026-10-09')
 const first=b.pick(file);b.state.date='2026-11-10';const second=b.search()
 z.resolve({items:[current],total:1});await second;a.resolve({items:[old],total:1});await first
 assert.equal(b.state.candidates[0].id,2)
})
test('late preview cannot bind a newly selected file',async()=>{
 const a=deferred();const b=createBinding({get:async()=>({items:[current],total:1}),post:()=>a.promise},'2026-11-10')
 await b.pick(file);const first=b.bind(current);await b.pick({rel_path:'different.mp4'})
 a.resolve({case_id:2});await first;assert.equal(b.payload(),null);assert.equal(b.state.preview,null)
})
test('typing a new search cancels pending preview even without pressing search',async()=>{
 const a=deferred();const b=createBinding({get:async()=>({items:[current],total:1}),post:()=>a.promise},'2026-11-10')
 await b.pick(file);const first=b.bind(current);b.state.query='other';b.invalidate()
 a.resolve({case_id:2});await first;assert.equal(b.payload(),null)
})
test('more than 50 daily cases remain selectable through pagination',async()=>{
 const calls=[];const b=createBinding({get:async url=>{calls.push(url);return {items:[current],total:70}}},'2026-11-10')
 await b.pick(file);await b.search(2)
 assert.equal(new URL('http://local'+calls[1]).searchParams.get('page'),'2');assert.equal(b.state.total,70)
 b.clear();assert.equal(b.state.file,null);assert.equal(b.payload(),null)
})
