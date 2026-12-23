<script setup lang="ts">
import {computed,onMounted,ref} from 'vue'
import {ApiError,errorMessage} from '../api'
import {SourceIcon} from '../source'
import CoDiff from './CoDiff.vue'
import CoModal from './CoModal.vue'
import {
 cancelHandoff,confirmHandoff,getHandoffTargets,handoffEligible,handoffStatus,pairHandoffTarget,
 isolatedConsent,isolatedProcessors,previewHandoff,replyToHandoff,revokeHandoffTarget,roundSuggestions,
 type IsolatedRunner,type HandoffAction,type HandoffResult,type HandoffRound,type HandoffTarget,
} from './handoffs'
import type {Annotation,Doc} from './types'

const props=defineProps<{
 doc:Doc
 rounds:HandoffRound[]
 initialIds:string[]
 initialRound?:string
 blocked:boolean
 decide:(roundId:string,items:Array<{id:string;action:HandoffAction}>)=>Promise<HandoffRound>
}>()
const emit=defineEmits<{close:[]; updated:[HandoffRound]; locate:[Annotation]}>()
const mode=ref<'choose'|'confirm'|'details'|'reply'>(props.initialRound?'details':'choose')
const activeId=ref(props.initialRound||'')
const draft=ref<HandoffRound|null>(null)
const targets=ref<HandoffTarget[]>([])
const targetsLoaded=ref(false)
const targetId=ref('')
const replaces=ref<string|null>(null)
const annotationIds=ref([...props.initialIds])
const instruction=ref('')
const error=ref('')
const busy=ref(false)
const pairing=ref(false)
const pairDevice=ref(''),pairAssistant=ref(''),pairSession=ref('')
const orcaTestEnabled=ref(false)
const enabledRunners=ref<Partial<Record<IsolatedRunner,string>>>({})
const pairMode=ref<IsolatedRunner|'synthetic'|'manual'>('manual')
const cloudConsent=ref(false),sendConsent=ref(false)
const runnerOptions: {id:IsolatedRunner;label:string}[]=[
 {id:'orca',label:'Orca 自动接单'},
 {id:'codex',label:'独立 Codex'},
 {id:'dsh',label:'DeepSeek Harness'},
]
const enabledOptions=computed(()=>runnerOptions.filter(item=>enabledRunners.value[item.id]))
const pairRunner=computed(()=>enabledOptions.value.find(item=>item.id===pairMode.value)?.id)
const pairCommand=ref('')
const pairCredential=ref('')
const question=ref<HandoffResult|null>(null)
const replyText=ref('')
const round=computed(()=>props.rounds.find(item=>item.id===activeId.value))
const target=computed(()=>targets.value.find(item=>item.id===targetId.value))
const available=computed(()=>props.doc.annotations.filter(handoffEligible))
const suggestions=computed(()=>round.value?roundSuggestions(round.value):[])
const active=computed(()=>round.value?.state==='waiting'||round.value?.state==='claimed')
const isolatedTarget=computed(()=>mode.value==='reply'?round.value?.target:draft.value?.target)
const invalidTarget=computed(()=>{
 const expected=isolatedTarget.value
 if(!expected)return false
 const current=targets.value.find(item=>item.id===expected.id)
 return !current?.paired_at || current.runner!==expected.runner || current.model!==expected.model
})
function targetMode(item:HandoffTarget){
 if(item.runner)return runnerOptions.find(option=>option.id===item.runner)?.label+' · 本机隔离'
 return item.channel==='orca'?'Orca 合成测试':item.session
}
const stalePreview=computed(()=>!!draft.value&&(
 draft.value.content_revision!==props.doc.content_revision||
 draft.value.packet.items.some(item=>!available.value.find(ann=>
  ann.id===item.annotation_id&&ann.version===item.version
 ))
))
const title=computed(()=>{
 if(mode.value==='choose')return '选择交接目标'
 if(mode.value==='confirm')return '确认交给 Agent'
 if(mode.value==='reply')return '回复追问'
 return round.value?.submitted_at?'本轮回稿':'交接进度'
})
const labels={suggestion:'修改建议',question:'追问',no_change:'无需修改'}

function fixedTime(value:string|null|undefined){
 return value?new Date(value).toLocaleString('zh-CN',{hour12:false,month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}):''
}
function locate(id:string){
 const ann=props.doc.annotations.find(item=>item.id===id)
 if(ann?.anchor_valid){
  emit('close')
  emit('locate',ann)
 }
}
async function run(fn:()=>Promise<void>){
 if(busy.value)return
 busy.value=true;error.value=''
 try{await fn()}
 catch(e){
  error.value=errorMessage(e)
  if(e instanceof ApiError&&e.status===409&&e.code==='handoff_preview_stale')draft.value=null
  if(e instanceof ApiError&&(e.status===404||['orca_test_disabled','isolated_runner_disabled'].includes(e.code??''))&&['confirm','reply'].includes(mode.value))await loadTargets().catch(()=>{})
 }
 finally{busy.value=false}
}
async function loadTargets(){
 const state=await getHandoffTargets()
 targets.value=state.items
 orcaTestEnabled.value=state.orca_test_enabled===true
 enabledRunners.value=state.isolated_runners??{}
 if((pairMode.value==='synthetic'&&!orcaTestEnabled.value)||
    (pairMode.value!=='manual'&&pairMode.value!=='synthetic'&&!pairRunner.value)){
  pairMode.value='manual'
  cloudConsent.value=false
 }
 targetsLoaded.value=true
}
onMounted(()=>{if(mode.value==='choose')void run(loadTargets)})
function choose(previous?:HandoffRound){
 if(previous){
  replaces.value=previous.parent_id?null:previous.id
  annotationIds.value=previous.packet.items.map(item=>item.annotation_id).filter(id=>available.value.some(ann=>ann.id===id))
  instruction.value=previous.packet.instruction||''
  targetId.value=''
 }
 draft.value=null;mode.value='choose';void run(loadTargets)
}
function preview(){
 void run(async()=>{
  draft.value=await previewHandoff(props.doc.id,targetId.value,annotationIds.value,instruction.value)
  sendConsent.value=false
  mode.value='confirm'
 })
}
function confirm(){
 const candidate=draft.value
 if(!candidate||invalidTarget.value||stalePreview.value||props.blocked||candidate.target.runner&&!sendConsent.value)return
 void run(async()=>{
  const confirmed=await confirmHandoff(candidate.id,replaces.value,isolatedConsent(candidate.target))
  openRound(confirmed)
 })
}
function openRound(value:HandoffRound){
 activeId.value=value.id
 emit('updated',value)
 mode.value='details'
}
function cancel(){
 if(round.value)void run(async()=>openRound(await cancelHandoff(activeId.value)))
}
function decide(items:HandoffResult[],action:HandoffAction){
 if(!items.length||props.blocked)return
 void run(async()=>openRound(await props.decide(activeId.value,items.map(item=>({id:item.id,action})))))
}
function answer(item:HandoffResult){
 question.value=item;replyText.value='';sendConsent.value=false;mode.value='reply'
 if(round.value?.target.runner)void run(loadTargets)
}
function sendReply(){
 const recipient=round.value?.target
 if(!question.value||!recipient||!replyText.value.trim()||props.blocked||
    (recipient.runner&&(!sendConsent.value||invalidTarget.value)))return
 const id=question.value.annotation_id
 void run(async()=>openRound(await replyToHandoff(activeId.value,id,replyText.value,isolatedConsent(recipient))))
}
function pair(){
 const runner=pairRunner.value
 const automatic=pairMode.value!=='manual'
 if(automatic&&(!cloudConsent.value||(!runner&&!(pairMode.value==='synthetic'&&orcaTestEnabled.value))))return
 void run(async()=>{
  const labels={device:pairDevice.value,assistant:pairAssistant.value}
  const value=await pairHandoffTarget(automatic
   ? {...labels,channel:'orca',consent:true,runner}
   : {...labels,session:pairSession.value})
  pairCommand.value=runner?`isolated-pair --runner ${runner}`:automatic?'orca-pair':'pair'
  pairCredential.value=value.credential
  targetId.value=value.id
  await loadTargets()
 })
}
function revoke(){
 if(!target.value)return
 const id=target.value.id
 void run(async()=>{await revokeHandoffTarget(id);targetId.value='';await loadTargets()})
}
function close(){
 if(!busy.value)emit('close')
}
</script>

<template>
 <CoModal :title="title" dialog-class="co-handoff-dialog" :can-close="()=>!busy" @close="close">
  <div class="co-handoff-flow">
   <p v-if="error" class="co-alert" role="alert">{{error}}</p>
   <template v-if="mode==='choose'">
    <h3>收件助手</h3>
    <label class="co-handoff-field">交接目标
     <select v-model="targetId" class="co-input" :disabled="busy">
      <option value="">请选择已配对目标</option>
      <option v-for="item in targets" :key="item.id" :value="item.id" :disabled="!item.paired_at">
       {{item.assistant}} · {{item.device}} · {{targetMode(item)}}{{item.paired_at?'':'（待配对）'}}
      </option>
     </select>
    </label>
    <p v-if="targetsLoaded&&!targets.some(item=>item.paired_at)" class="co-muted" role="status">目前没有已配对目标。</p>
    <div v-if="target" class="co-handoff-target">
     <strong>{{target.assistant}}</strong>
     <p>设备 · {{target.device}}</p>
     <p v-if="target.runner" class="co-muted">{{targetMode(target)}} · {{target.model}}</p>
     <p v-else-if="target.channel==='orca'" class="co-muted">Orca 本机测试 · 每单新对话</p>
     <template v-else>
      <p>固定会话 · {{target.session}}</p>
      <p class="co-muted">本地手动连接 · 当前账号</p>
     </template>
    </div>
    <div class="co-handoff-actions">
     <button class="co-button" type="button" :disabled="busy" @click="run(loadTargets)">刷新配对</button>
     <button class="co-button" type="button" :aria-expanded="pairing" :disabled="busy" @click="pairing=!pairing">配对本地连接程序</button>
    </div>
    <form v-if="pairing" class="co-handoff-target" @submit.prevent="pair">
     <template v-if="!pairCredential">
      <fieldset class="co-handoff-target" @change="cloudConsent=false">
       <legend>配对方式</legend>
       <label class="co-handoff-option"><input v-model="pairMode" type="radio" value="manual">手动接单</label>
       <label v-for="option in enabledOptions" :key="option.id" class="co-handoff-option">
        <input v-model="pairMode" type="radio" :value="option.id">{{option.label}} · 本机隔离
       </label>
       <label v-if="orcaTestEnabled" class="co-handoff-option"><input v-model="pairMode" type="radio" value="synthetic">Orca 合成测试</label>
      </fieldset>
      <label class="co-handoff-field">设备名称<input v-model.trim="pairDevice" class="co-input" required maxlength="120"></label>
      <label class="co-handoff-field">助手名称<input v-model.trim="pairAssistant" class="co-input" required maxlength="120"></label>
      <template v-if="pairRunner">
       <p class="co-handoff-note">本机隔离模式仅适用于已公开稿件。{{pairRunner==='orca'?'Orca 只接收任务编号。':'由所选处理端直接处理，无 Orca 接单。'}}</p>
       <p>实际处理端 · {{isolatedProcessors[pairRunner]}}</p>
       <p>云模型 · {{enabledRunners[pairRunner]}}</p>
       <label class="co-handoff-option"><input v-model="cloudConsent" type="checkbox" required>同意由本机隔离进程将所选材料交给该云模型处理。</label>
      </template>
      <template v-else-if="pairMode==='synthetic'">
       <p class="co-muted">本机测试 · 仅限合成稿。Orca 每单新建对话。</p>
       <label class="co-handoff-option"><input v-model="cloudConsent" type="checkbox" required>同意以 Orca 本机测试方式交接，将所选材料交由模型处理。</label>
      </template>
      <template v-else>
       <label class="co-handoff-field">固定会话编号<input v-model.trim="pairSession" class="co-input" required maxlength="128" pattern="[A-Za-z0-9_\-]+"></label>
       <p class="co-muted">本地手动连接由你在指定设备和会话接单。</p>
      </template>
      <button class="co-button" type="submit" :disabled="busy||(pairMode!=='manual'&&!cloudConsent)">生成配对凭据</button>
     </template>
     <template v-else>
      <label class="co-handoff-field">一次性显示的配对凭据<input class="co-input" :value="pairCredential" readonly autocomplete="off" spellcheck="false"></label>
      <p class="co-muted">在配对设备运行连接程序的 {{pairCommand}} 命令，在提示处输入凭据，再点「刷新配对」。</p>
      <button class="co-button" type="button" @click="pairCredential='';pairing=false">隐藏凭据</button>
     </template>
     <button v-if="target" class="co-button" type="button" :disabled="busy" @click="revoke">撤销此目标配对</button>
    </form>
    <fieldset class="co-handoff-target">
     <legend>本轮批注</legend>
     <label v-for="ann in available" :key="ann.id" class="co-handoff-option">
      <input v-model="annotationIds" type="checkbox" :value="ann.id">
      <span>{{ann.instruction||ann.quote_text||'插入点'}}</span>
     </label>
     <p v-if="!available.length" class="co-muted">没有可交接的批注。</p>
    </fieldset>
    <label class="co-handoff-field">补充要求<textarea v-model="instruction" class="co-input" rows="3" maxlength="4000"/></label>
   </template>
   <template v-else-if="mode==='confirm'">
    <template v-if="draft">
     <div class="co-handoff-target">
      <h3>收件助手</h3>
      <strong>{{draft.target.assistant}}</strong>
      <p>设备 · {{draft.target.device}}</p>
      <template v-if="draft.target.runner">
       <p>接单 · {{draft.target.runner==='orca'?'Orca，仅接收任务编号':'连接程序直接领取'}}</p>
       <p>实际处理端 · {{isolatedProcessors[draft.target.runner]}}</p>
       <p>云模型 · {{draft.target.model}}</p>
       <p v-if="!invalidTarget" class="co-muted">已完成配对检查。连接程序每轮复验隔离，失败即暂停。</p>
      </template>
      <p v-else-if="draft.target.channel==='orca'" class="co-muted">Orca 本机测试 · 每单新对话</p>
      <template v-else>
       <p>固定会话 · {{draft.target.session}}</p>
       <p class="co-muted">本地手动连接 · {{draft.author_label}}</p>
      </template>
      <p v-if="invalidTarget" class="co-alert" role="alert">无法核对连接，已暂停发送。</p>
      <button v-if="invalidTarget" class="co-button" type="button" :disabled="busy" @click="run(loadTargets)">重新核对连接</button>
     </div>
     <div class="co-handoff-target">
      <h3>本次只交接 {{draft.packet.items.length}} 条</h3>
      <article v-for="item in draft.packet.items" :key="item.annotation_id" class="co-handoff-row">
       <p><strong>原文</strong> {{item.quote||'插入点'}}</p>
       <p v-if="item.instruction"><strong>批注</strong> {{item.instruction}}</p>
       <p v-for="mark in item.mark_instructions" :key="mark"><strong>标记指令</strong> {{mark}}</p>
      </article>
      <p v-if="draft.packet.instruction"><strong>补充要求</strong> {{draft.packet.instruction}}</p>
     </div>
     <p v-if="stalePreview" class="co-alert" role="alert">原文或批注已更新，请重新核对。</p>
     <label v-if="draft.target.runner" class="co-handoff-note co-handoff-option">
      <input v-model="sendConsent" type="checkbox">
      <span>我确认使用已公开稿件，同意由本机隔离进程将所选 {{draft.packet.items.length}} 条批注、对应原文和补充要求交给 {{draft.target.model}} 处理。</span>
     </label>
     <p v-else class="co-handoff-note">确认后只向上方固定目标发送任务通知。对方接单后才能读取这 {{draft.packet.items.length}} 条已确认材料。</p>
     <p v-if="draft.target.channel==='orca'&&!draft.target.runner" class="co-handoff-note">仅限合成稿。接单后，仅将本次选中的批注和确认材料交由模型处理。</p>
     <p v-if="replaces" class="co-handoff-note">改派会关闭原交接。原任务的外部调用仍可能计费。</p>
    </template>
   </template>
   <template v-else-if="mode==='details'&&round">
    <div class="co-handoff-target" aria-live="polite">
     <h3>{{round.target.runner&&round.target.runner!=='orca'&&!round.bridge_issue&&!round.stale&&round.state==='claimed'?'已领取，等待回稿':handoffStatus(round)}}</h3>
     <p v-if="round.delivered_at">
      {{round.target.runner&&round.target.runner!=='orca'?'连接程序已收到任务':round.target.channel==='orca'&&round.state==='waiting'?'已通知助手，接单后才发送材料':'已通知'}} · {{fixedTime(round.delivered_at)}}
     </p>
     <p v-if="round.claimed_at">接单 · {{fixedTime(round.claimed_at)}}</p>
     <p v-if="round.submitted_at">回稿 · {{fixedTime(round.submitted_at)}}</p>
     <strong>{{round.target.assistant}}</strong>
     <p>设备 · {{round.target.device}}</p>
     <p v-if="round.target.runner">{{targetMode(round.target)}} · {{isolatedProcessors[round.target.runner]}}</p>
     <p v-else-if="round.target.channel==='orca'">Orca 本机测试 · 每单新对话</p>
     <p v-else>固定会话 · {{round.target.session}}</p>
     <p v-if="round.model" class="co-muted">{{round.target.runner?'处理模型':'声明模型'}} · {{round.model}}</p>
     <p v-if="round.claimed_at" class="co-muted">费用未知</p>
    </div>
    <p v-if="round.stale" class="co-alert" role="status">原文或批注已更新。旧回稿仅供对照，请按新版重新选择批注。</p>
    <p v-if="active&&round.bridge_issue==='connection'" class="co-alert" role="status">
     {{round.target.runner?'无法核实本轮隔离处理条件。材料尚未发送，交接已暂停。':'无法核对本机与助手的连接。材料尚未发送，交接已暂停。'}}
    </p>
    <p v-if="active&&round.bridge_issue==='return_unknown'" class="co-alert" role="status">回稿状态待核对，可能已交付材料。请核对本轮结果。</p>
    <template v-if="active">
     <div class="co-handoff-target">
      <h3>本轮交接 · 已回 0 / {{round.packet.items.length}} 条</h3>
      <p v-for="item in round.packet.items" :key="item.annotation_id" class="co-handoff-row">
       {{item.instruction||item.question||item.quote||'插入点'}}
      </p>
     </div>
     <div class="co-handoff-actions">
      <button class="co-button" type="button" :disabled="busy" @click="cancel">撤回交接</button>
      <button class="co-button" type="button" :disabled="busy||blocked||!!round.parent_id" @click="choose(round)">改派助手</button>
     </div>
     <p class="co-handoff-note">撤回或改派后停止接收原任务的回稿。已发出的外部调用仍可能计费。</p>
    </template>
    <article v-for="item in round.items" :key="item.id" class="co-handoff-target">
     <h3>{{labels[item.kind]}}</h3>
     <p v-if="round.packet.items.find(anchor=>anchor.annotation_id===item.annotation_id)?.instruction" class="co-muted">
      {{round.packet.items.find(anchor=>anchor.annotation_id===item.annotation_id)?.instruction}}
     </p>
     <CoDiff v-if="item.kind==='suggestion'" readable
      :before="round.anchors.find(anchor=>anchor.annotation_id===item.annotation_id)?.quote||''" :after="item.text"/>
     <p v-else class="co-handoff-text">{{item.text}}</p>
     <p v-if="item.decision" class="co-muted">{{item.decision==='accept'?'已采纳':'已处理'}} · {{item.decider_label}} · {{fixedTime(item.decided_at)}}</p>
     <div class="co-handoff-actions">
      <button class="co-button" type="button" :disabled="blocked||!doc.annotations.some(ann=>ann.id===item.annotation_id&&ann.anchor_valid)" @click="locate(item.annotation_id)">定位原文</button>
      <template v-if="!item.decision">
       <button v-if="item.kind==='question'&&!rounds.some(child=>child.reply_to===item.id&&['waiting','claimed','returned'].includes(child.state))"
        class="co-button" type="button" :disabled="busy||blocked||round.stale" @click="answer(item)">回复追问</button>
       <span v-else-if="item.kind==='question'" class="co-muted">已发送回复</span>
       <button v-if="item.kind==='question'&&(round.stale||rounds.some(child=>child.reply_to===item.id&&child.state==='returned'))"
        class="co-button" type="button" :disabled="busy||blocked" @click="decide([item],'reject')">归档追问</button>
       <button v-if="item.kind!=='question'" class="co-button" type="button" :disabled="busy||blocked" @click="decide([item],'reject')">{{item.kind==='suggestion'?'驳回':'归档'}}</button>
       <button v-if="item.kind==='suggestion'" class="co-button co-primary" type="button" :disabled="busy||blocked||round.stale" @click="decide([item],'accept')">采纳</button>
      </template>
     </div>
    </article>
    <button v-if="suggestions.length>1" class="co-button co-primary" type="button" :disabled="busy||blocked" @click="decide(suggestions,'accept')">仅采纳本轮 {{suggestions.length}} 条建议</button>
    <button v-if="suggestions.length>1" class="co-button" type="button" :disabled="busy||blocked" @click="decide(suggestions,'reject')">驳回本轮 {{suggestions.length}} 条建议</button>
    <button v-if="!active&&(round.stale||round.state==='cancelled'||round.state==='expired')&&!round.parent_id" class="co-button" type="button" :disabled="busy||blocked" @click="choose(round)">重新选择批注</button>
   </template>
   <template v-else-if="mode==='reply'&&round&&question">
    <div class="co-handoff-target"><strong>{{round.target.assistant}}</strong><p class="co-handoff-text">{{question.text}}</p></div>
    <label class="co-handoff-field">你的回复<textarea v-model="replyText" class="co-input" rows="4" maxlength="4000"/></label>
    <template v-if="round.target.runner">
     <p>{{targetMode(round.target)}} · {{isolatedProcessors[round.target.runner]}} · {{round.target.model}}</p>
     <p v-if="invalidTarget&&!busy" class="co-alert" role="alert">无法核对原配对目标，已暂停发送。</p>
     <button v-if="invalidTarget" class="co-button" type="button" :disabled="busy" @click="run(loadTargets)">重新核对连接</button>
     <label class="co-handoff-note co-handoff-option"><input v-model="sendConsent" type="checkbox">
      <span>我确认使用已公开稿件，同意将本条追问和回复交给原云模型处理。</span>
     </label>
    </template>
    <p v-else-if="round.target.channel==='orca'" class="co-handoff-note">在 {{round.target.device}} 新建 Orca 对话，仅将此追问和回复交由模型处理。</p>
    <p v-else class="co-handoff-note">只向 {{round.target.device}} 的固定会话 {{round.target.session}} 发出此追问和回复。</p>
   </template>
   <p v-else class="co-muted" role="status">正在读取交接。</p>
  </div>
  <template v-if="mode!=='details'" #footer>
   <button v-if="mode==='choose'" class="co-button co-primary" type="button" :disabled="busy||blocked||!target?.paired_at||!annotationIds.length" @click="preview">核对发送范围</button>
   <template v-else-if="mode==='confirm'">
    <button class="co-button" type="button" :disabled="busy" @click="choose()">返回修改</button>
    <button class="co-button co-primary" type="button" :disabled="busy||blocked||!draft||invalidTarget||stalePreview||!!draft.target.runner&&!sendConsent" @click="confirm">确认发送{{draft?' '+draft.packet.items.length+' 条':''}}</button>
   </template>
   <template v-else-if="mode==='reply'">
    <button class="co-button" type="button" :disabled="busy" @click="mode='details'">返回回稿</button>
    <button class="co-button co-primary" type="button" :disabled="busy||blocked||!replyText.trim()||!!round?.target.runner&&(!sendConsent||invalidTarget)" @click="sendReply">发送回复</button>
   </template>
  </template>
 </CoModal>
</template>
