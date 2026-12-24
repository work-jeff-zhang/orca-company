"""Independent boundary tests for the three historical tasks. Never included in the input."""
EXTRA={
'stream':r'''
import test from 'node:test';
import assert from 'node:assert/strict';
import {mergeAgentDisplayFrame as merge} from './analysis-display-stream.ts';
const make=(n,id='a',update='delta')=>({item_id:id,stream_id:id,sequence:n,kind:'message',update,payload:{text:String(n)}});
test('gap drops only the affected stream, preserves original input',()=>{
  const orig=[make(1),make(2,'b')], before=structuredClone(orig);
  assert.deepEqual(merge(orig,make(5),2),{gap:true,frames:[orig[1]]});
  assert.deepEqual(orig,before);
  assert.deepEqual(merge(orig,make(2),2,true),{gap:false,frames:orig});
});
test('wait does not create a gap, first snapshot still replaces the disconnected tail',()=>{
  const tail=[make(1,'b')], snap=make(6,'a','snapshot');
  assert.deepEqual(merge(tail,make(5),4,true),{frames:tail,gap:false});
  assert.deepEqual(merge(tail,snap,5,true),{frames:[...tail,snap],gap:false});
  assert.deepEqual(merge([],snap),{frames:[snap],gap:true});
});
test('full buffer evicts oldest when appending distinct items',()=>{
  let rows=[];
  for(let i=1;i<=70;i++)rows=merge(rows,make(i,'id'+i),i-1).frames;
  assert.equal(rows.length,64);assert.equal(rows[0].sequence,7);
});
''',
'quantity':r'''
import test from 'node:test';
import assert from 'node:assert/strict';
import {quantitySum as add,quantityDifference as sub,inputQuantityRange as bounds,inputQuantitySuggestion as suggest} from './quantity.ts';
const fmt=n=>String(n/1000000n)+('.'+String(n%1000000n).padStart(6,'0')).replace(/0+$/,'').replace(/\.$/,'');
test('exact sums and differences across decimal carry and borrow',()=>{
 const numbers=[0n,1n,10n,499999n,999999n,1000000n,1000001n,9007199254740993000001n,999999999999999999999999n];
 for(const x of numbers)for(const y of numbers){
   assert.equal(add(fmt(x),fmt(y)),fmt(x+y));
   assert.equal(sub(fmt(x),fmt(y)),x>=y?fmt(x-y):undefined);
 }
});
test('no implicit numeric coercion or excess decimals',()=>{
 for(const v of ['.1','1.','1.1234567','-0','+5','1e5',' 1','1 2','0xF','Infinity','',',']){
  assert.equal(add(v,'2'),undefined);assert.equal(sub('3',v),undefined);
  assert.equal(bounds(v,1),undefined);assert.equal(suggest(v,1),undefined);
 }
 assert.equal(suggest(undefined,2),undefined);
});
test('truncate without rounding, suggestions must be exact and positive',()=>{
 for(const p of [-1,0,1,2,3,6]){
  const k=Math.max(0,Math.min(p,2));
  assert.deepEqual(bounds('99999999999999999.999999',p),{min:['1','0.1','0.01'][k],max:['99999999999999999','99999999999999999.9','99999999999999999.99'][k]});
  assert.equal(suggest('0.000000',p),undefined);assert.equal(suggest('20.100000',p),k?'20.1':undefined);
  assert.equal(suggest('0.001000',p),undefined);
 }
});
''',
'history':r'''
test('list identity includes href, scope and rollback independently',()=>{
 browser();ensureReadHistory(scope,path);
 const initial=structuredClone(window.history.state);
 const set=(state,url=path)=>window.history.replaceState(state,'',url);
 const change=patch=>set({...initial,[readHistoryKey]:{...initial[readHistoryKey],...patch}});
 assert.equal(syncReadHistoryView(),true);
 set(initial,path+'#new');assert.equal(syncReadHistoryView(),false);
 set(initial);assert.equal(syncReadHistoryView(),false);
 change({scope:'other'});assert.equal(syncReadHistoryView(),false);
 set(initial);assert.equal(syncReadHistoryView(),false);
 change({rollback:999});assert.equal(syncReadHistoryView(),false);
 set({});assert.equal(syncReadHistoryView(),false);
 set(initial);assert.equal(syncReadHistoryView(),false);
});
test('programmatic changes become the next comparison point and query changes split owners',()=>{
 const h=browser();ensureReadHistory(scope,path);
 pushReadHistory(path,{resetPages:true});assert.equal(syncReadHistoryView(),true);
 const x=readHistoryEntry();pushReadHistory(path+'#detail',{keepList:true});
 assert.notEqual(readHistoryEntry(),x);
 const y=readHistoryEntry();pushReadHistory(path+'#detail',{keepList:true});
 assert.equal(readHistoryEntry(),y);window.history.go(-1);assert.equal(syncReadHistoryView(),true);
 window.history.go(-1);assert.equal(syncReadHistoryView(),false);
});
test('restore updates the cached view and drops stale return links', async()=>{
 const {restoreReadHistory}=await import('./readHistory.ts');
 browser();ensureReadHistory(scope,path);
 const state=structuredClone(window.history.state);
 restoreReadHistory(state,path);
 assert.equal(syncReadHistoryView(),true);
 window.history.replaceState(state,'',path);
 assert.equal(syncReadHistoryView(),false);
});
'''
}
def body(task,original):
    if task!='history':return EXTRA[task]
    return original.split("test('history entries keep")[0]+EXTRA[task]
