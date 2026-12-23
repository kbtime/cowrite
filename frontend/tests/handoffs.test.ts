import {flushPromises,mount} from '@vue/test-utils'
import {afterEach,describe,expect,it,vi} from 'vitest'
import CoHandoff from '../src/workbench/CoHandoff.vue'
import CoRevisionPane from '../src/workbench/CoRevisionPane.vue'
import CoRevisionEvents from '../src/workbench/CoRevisionEvents.vue'
import type {HandoffRound,HandoffTarget} from '../src/workbench/handoffs'
import type {Annotation,Doc} from '../src/workbench/types'

const now='2026-12-23T03:00:00Z'
const annotation=(id:string,instruction:string):Annotation=>({
 id,doc_id:'doc_a',kind:'modify',anchor_id:id,quote_text:`原文 ${id}`,context_before:'',context_after:'',
 start:0,end:4,anchor_valid:true,instruction,status:'open',proposal_text:null,proposal_note:null,proposal_model:null,
 version:1,created_at:now,updated_at:now,
})
const annotations=[
 annotation('a1','批注一'),annotation('a2','私密哨兵二'),annotation('a3','批注三'),
 annotation('a4','私密哨兵四'),annotation('a5','批注五'),
]
const doc={
 id:'doc_a',title:'同名',annotations,status:'revising',content_revision:1,sync_version:1,
 processed_count:0,
} as Doc
const target:HandoffTarget={
 id:'target_a',assistant:'合成助手',device:'工作设备',session:'fixed-synthetic',paired_at:now,channel:'manual',
}
const selected=[annotations[0]!,annotations[2]!,annotations[4]!]
const packet={instruction:'保留口语感',items:selected.map(ann=>({
 annotation_id:ann.id,kind:ann.kind,quote:ann.quote_text,instruction:ann.instruction,version:ann.version,
}))}
const round:HandoffRound={
 id:'handoff_a',doc_id:doc.id,parent_id:null,reply_to:null,state:'preview',stale:false,target,
 author_label:'管理员',content_revision:1,confirmed_at:null,delivered_at:null,claimed_at:null,submitted_at:null,
 model:null,anchors:packet.items,packet,items:[],
}
const json=(body:unknown,status=200)=>new Response(JSON.stringify(body),{status,headers:{'Content-Type':'application/json'}})
const button=(label:string)=>Array.from(document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button'))
 .find(el=>el.textContent?.trim()===label)!

afterEach(()=>{
 vi.restoreAllMocks()
 document.body.innerHTML=''
 document.body.style.overflow=''
 delete document.documentElement.dataset.outlineInput
})

describe('handoff workbench',()=>{
 it('offers Orca pairing only with the test gate and sends consent without a session id',async()=>{
  const pair=vi.fn()
  const fetcher=vi.spyOn(globalThis,'fetch').mockImplementation(async (_,init)=>{
   if(init?.method==='POST'){
    pair(JSON.parse(String(init.body)))
    return json({id:'orca_target',credential:'synthetic-pairing-value'},201)
   }
   return json({items:[target],orca_test_enabled:true})
  })
  const wrapper=mount(CoHandoff,{attachTo:document.body,props:{
   doc,rounds:[],initialIds:['a1'],blocked:false,decide:vi.fn(),
  }})
  try{
   await flushPromises()
   button('配对本地连接程序').click()
   await flushPromises()
   const dialog=document.querySelector('[role="dialog"]')!
   const radio=dialog.querySelector<HTMLInputElement>('input[value="synthetic"]')!
   radio.checked=true
   radio.dispatchEvent(new Event('change',{bubbles:true}))
   await flushPromises()
   expect(dialog.textContent).toContain('每单新建对话')
   expect(dialog.textContent).not.toContain('固定会话编号')
   expect(button('生成配对凭据').disabled).toBe(true)
   const fields=dialog.querySelectorAll<HTMLInputElement>('form input[type=text], form input:not([type])')
   for(const [index,value] of ['Synthetic local','Synthetic assistant'].entries()){
    fields[index]!.value=value
    fields[index]!.dispatchEvent(new Event('input',{bubbles:true}))
   }
   const consent=dialog.querySelector<HTMLInputElement>('form input[type=checkbox]')!
   consent.checked=true
   consent.dispatchEvent(new Event('change',{bubbles:true}))
   await flushPromises()
   dialog.querySelector('form')!.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}))
   await flushPromises()
   expect(pair).toHaveBeenCalledWith({device:'Synthetic local',assistant:'Synthetic assistant',channel:'orca',consent:true})
   expect(fetcher).toHaveBeenCalled()
  }finally{wrapper.unmount()}
 })

 it('requires cloud consent for a pinned direct Codex round and hides disabled runners',async()=>{
  const direct:HandoffTarget={...target,channel:'orca',session:null,runner:'codex',model:'gpt-6.2-sol'}
  const draft={...round,target:direct}
  const confirm=vi.fn()
  vi.spyOn(globalThis,'fetch').mockImplementation(async(input,init)=>{
   const url=String(input)
   if(url.endsWith('/preview'))return json(draft,201)
   if(url.endsWith('/confirm')){
    confirm(JSON.parse(String(init?.body)))
    return json({...draft,state:'waiting'})
   }
   return json({items:[direct],isolated_runners:{codex:'gpt-6.2-sol'}})
  })
  const wrapper=mount(CoHandoff,{attachTo:document.body,props:{
   doc,rounds:[],initialIds:selected.map(ann=>ann.id),blocked:false,decide:vi.fn(),
  }})
  try{
   await flushPromises()
   button('配对本地连接程序').click()
   await flushPromises()
   const dialog=document.querySelector('[role="dialog"]')!
   expect(dialog.querySelector('input[value="codex"]')).toBeTruthy()
   expect(dialog.querySelector('input[value="orca"],input[value="agy"],input[value="synthetic"]')).toBeNull()
   const select=dialog.querySelector('select')!
   select.value=direct.id
   select.dispatchEvent(new Event('change',{bubbles:true}))
   await flushPromises()
   button('核对发送范围').click()
   await flushPromises()
   expect(dialog.textContent).toContain('连接程序直接领取')
   expect(dialog.textContent).toContain('gpt-6.2-sol')
   expect(dialog.textContent).toContain('已公开稿件')
   expect(button('确认发送 3 条').disabled).toBe(true)
   expect(confirm).not.toHaveBeenCalled()
   const consent=dialog.querySelector<HTMLInputElement>('input[type=checkbox]')!
   consent.checked=true
   consent.dispatchEvent(new Event('change',{bubbles:true}))
   await flushPromises()
   button('确认发送 3 条').click()
   await flushPromises()
   expect(confirm).toHaveBeenCalledWith({
    replaces:null,isolated:{target_id:direct.id,runner:'codex',model:'gpt-6.2-sol',consent:true},
   })
  }finally{wrapper.unmount()}
 })

 it('separates Orca notification from material and reports uncertain returns',async()=>{
  const waiting:HandoffRound={
   ...round,target:{...target,channel:'orca',session:null},state:'waiting',delivered_at:now,
  }
  const wrapper=mount(CoHandoff,{attachTo:document.body,props:{
   doc,rounds:[waiting],initialIds:[],initialRound:waiting.id,blocked:false,decide:vi.fn(),
  }})
  try{
   await flushPromises()
   const dialog=document.querySelector('[role="dialog"]')!
   expect(dialog.textContent).toContain('已通知助手，接单后才发送材料')
   expect(dialog.textContent).not.toContain('固定会话')
   await wrapper.setProps({rounds:[{...waiting,state:'claimed',bridge_issue:'return_unknown'}]})
   expect(dialog.textContent).toContain('回稿状态待核对')
   expect(dialog.textContent).not.toContain('材料尚未发送')
  }finally{wrapper.unmount()}
 })

 it('archives empty stale rounds while preserving original pending annotations',async()=>{
  vi.spyOn(globalThis,'fetch').mockImplementation(async()=>json({items:[],record_count:0,item_count:0}))
  const handoffs:HandoffRound[]=[
   {...round,id:'ended',state:'stale',stale:true,confirmed_at:now},
   {...round,id:'expired',state:'expired',confirmed_at:now},
   {...round,id:'waiting',state:'waiting',confirmed_at:now},
  ]
  const wrapper=mount(CoRevisionPane,{props:{doc,diffs:[],busy:false,streaming:false,conflict:false,active:'',handoffs}})
  try{
   expect(wrapper.findAll('article.co-handoff-selection')).toHaveLength(1)
   expect(wrapper.findAll('[data-annotation-card]')).toHaveLength(5)
   expect(wrapper.get('[role="tablist"]').text()).toContain('待处理 5')
   await wrapper.findAll('[role="tab"]')[1]!.trigger('click')
   expect(wrapper.findAll('article.co-handoff-selection')).toHaveLength(2)
   expect(wrapper.findAll('[role="tab"]')[1]!.text()).toBe('已处理 2')
  }finally{wrapper.unmount()}
 })

 it('renders return and decision provenance with distinct local timestamps',async()=>{
  vi.useFakeTimers()
  const decided='2026-12-23T03:12:00Z'
  const item={id:2,action:'accept',contributes:true,detail:{handoff_assistant:'合成助手',handoff_submitted_at:now}}
  const event={id:1,action:'handoff_decide',actor_kind:'user',actor_label:'人工验收人',created_at:decided,item_count:1}
  vi.spyOn(globalThis,'fetch').mockImplementation(async input=>String(input).includes('/revision-events/1')
   ?json({items:[item],next_after:null}):json({items:[event],item_count:1,record_count:1,next_before:null}))
  const wrapper=mount(CoRevisionEvents,{props:{doc,active:true,annotation:null,safeLocate:false,filters:{type:'',person:'',date:'',query:''}}})
  try{
   await vi.advanceTimersByTimeAsync(120)
   await flushPromises()
   await wrapper.get('.co-card-toggle').trigger('click')
   await flushPromises()
   expect(wrapper.text()).toContain('人工验收人')
   expect(wrapper.text()).toContain('合成助手')
   expect(wrapper.get(`time[datetime="${decided}"]`).text()).toBe(new Date(decided).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'}))
   expect(wrapper.get(`time[datetime="${now}"]`).text()).toContain(new Date(now).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'}))
  }finally{wrapper.unmount();vi.useRealTimers()}
 })

 it('keeps checked scope across filters and leaves the built-in revision set separate',async()=>{
  const wrapper=mount(CoRevisionPane,{props:{doc,diffs:[],busy:false,streaming:false,conflict:false,active:''}})
  try{
   const boxes=wrapper.findAll<HTMLInputElement>('input[type=checkbox]')
   expect(boxes).toHaveLength(5)
   for(const index of [0,2,4])await boxes[index]!.setValue(true)
   await wrapper.get('.co-rev-filter-toggle').trigger('click')
   await wrapper.get('input[aria-label="搜索修订记录"]').setValue('批注三')
   expect(wrapper.findAll('[data-annotation-card]')).toHaveLength(1)
   await wrapper.findAll('button').find(el=>el.text()==='交给 Agent')!.trigger('click')
   expect(wrapper.emitted('handoff')).toEqual([[['a1','a3','a5']]])
   await wrapper.get('.co-rev-ai-btn').trigger('click')
   expect(wrapper.emitted('revise')?.[0]?.[0]).toEqual(['a3'])
  }finally{wrapper.unmount()}
 })

 it('shows the fixed target and exact selected material before sending after confirmation',async()=>{
  const fetcher=vi.spyOn(globalThis,'fetch').mockImplementation(async (input,init)=>{
   const path=String(input)
   if(path.endsWith('/targets'))return json({items:[target]})
   if(path.endsWith('/preview')){
    expect(JSON.parse(String(init?.body))).toEqual({target_id:target.id,annotation_ids:['a1','a3','a5'],instruction:'保留口语感'})
    return json(round,201)
   }
   if(path.endsWith('/confirm'))return json({...round,state:'waiting',confirmed_at:now})
   throw new Error('unexpected endpoint')
  })
  const wrapper=mount(CoHandoff,{attachTo:document.body,props:{
   doc,rounds:[],initialIds:['a1','a3','a5'],blocked:false,decide:vi.fn(),
  }})
  try{
   await flushPromises()
   document.querySelector<HTMLSelectElement>('[role="dialog"] select')!.value=target.id
   document.querySelector('[role="dialog"] select')!.dispatchEvent(new Event('change',{bubbles:true}))
   const textarea=document.querySelector<HTMLTextAreaElement>('[role="dialog"] textarea')!
   textarea.value='保留口语感';textarea.dispatchEvent(new Event('input',{bubbles:true}))
   await flushPromises()
   button('核对发送范围').click()
   await flushPromises()
   const text=document.querySelector('[role="dialog"]')!.textContent
   expect(text).toContain('fixed-synthetic')
   expect(text).toContain('工作设备')
   expect(text).toContain('对方接单后才能读取')
   expect(text).toContain('批注五')
   expect(text).not.toContain('私密哨兵')
   expect(fetcher.mock.calls.some(([url])=>String(url).endsWith('/confirm'))).toBe(false)
   button('确认发送 3 条').click()
   await flushPromises()
   expect(wrapper.emitted('updated')?.[0]?.[0]).toMatchObject({state:'waiting'})
  }finally{wrapper.unmount()}
 })

 it('only batches suggestions and disables stale single or batch acceptance',async()=>{
  const items:HandoffRound['items']=[
   {id:'p1',annotation_id:'a1',kind:'suggestion',text:'建议一',decision:null,decided_at:null,decider_label:null},
   {id:'p2',annotation_id:'a3',kind:'suggestion',text:'建议三',decision:null,decided_at:null,decider_label:null},
   {id:'p3',annotation_id:'a5',kind:'question',text:'缺几个？',decision:null,decided_at:null,decider_label:null},
  ]
  const returned:HandoffRound={...round,items,state:'returned',submitted_at:now}
  const decide=vi.fn().mockResolvedValue(returned)
  const wrapper=mount(CoHandoff,{attachTo:document.body,props:{
   doc,rounds:[returned],initialIds:[],initialRound:returned.id,blocked:false,decide,
  }})
  try{
   button('仅采纳本轮 2 条建议').click()
   await flushPromises()
   expect(decide).toHaveBeenCalledWith(returned.id,[{id:'p1',action:'accept'},{id:'p2',action:'accept'}])
   await wrapper.setProps({rounds:[{...returned,stale:true}]})
   expect(button('采纳').disabled).toBe(true)
   expect(button('仅采纳本轮 2 条建议')).toBeUndefined()
   expect(button('回复追问').disabled).toBe(true)
  }finally{wrapper.unmount()}
 })

 it.each(['keyboard','pointer'])('respects %s focus when the confirmation dialog opens',async modality=>{
  document.documentElement.dataset.outlineInput=modality
  const trigger=document.createElement('button')
  document.body.append(trigger)
  trigger.focus()
  const wrapper=mount(CoHandoff,{attachTo:document.body,props:{
   doc,rounds:[{...round,state:'waiting'}],initialIds:[],initialRound:round.id,blocked:false,decide:vi.fn(),
  }})
  try{
   await flushPromises()
   if(modality==='keyboard')expect(document.activeElement?.getAttribute('aria-label')).toBe('关闭')
   else expect(document.activeElement).toBe(trigger)
   document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))
   expect(wrapper.emitted('close')).toHaveLength(1)
  }finally{wrapper.unmount()}
  expect(document.activeElement).toBe(trigger)
 })
})
