'use strict';
// 一覧の質問と、今開いているノートの質問は別々に持つ。閉じたノートの質問は残さない。
const librarySearch={scope:'all'};
let searchView=librarySearch,activeQuery=null;
const changedText=()=>t('会話記録が変わりました。もう一度検索してください。');
const scopeName=scope=>scope==='one'?t('このノート'):t('全ノート');
function setupSearch(){
  $('queryBar').onsubmit=e=>{e.preventDefault();runQuery()};
  $('queryScope').onchange=paintMode;
  $('keyword').onclick=()=>changeMode(false);
  $('askAI').onclick=()=>changeMode(true);
  $('queryModel').onchange=()=>searchView.model=$('queryModel').title=$('queryModel').value;
  $('dayPick').onclick=()=>{
    $('queryDay').hidden=!$('queryDay').hidden;
    if(!$('queryDay').hidden)$('queryDate').focus();
  };
  $('queryDate').onchange=paintMode;
  $('clearDay').onclick=()=>{$('queryDate').value='';$('queryDay').hidden=true;paintMode()};
  $('endQuery').onclick=()=>closeResults();
  $('results').oncancel=e=>{e.preventDefault();closeResults()};
  $('toMatches').onclick=()=>showResults();
  const resize=()=>{
    const v=window.visualViewport;
    const extra=v&&v.scale===1?Math.max(0,innerHeight-v.height-v.offsetTop):0;
    document.documentElement.classList.toggle('typing',extra>100);
    document.documentElement.style.setProperty('--lift',extra+'px');
    document.documentElement.style.setProperty('--query-height',$('queryBar').offsetHeight+'px');
    document.documentElement.style.setProperty('--player-height',$('dock').offsetHeight+'px');
  };
  const observer=new ResizeObserver(resize);
  for(const id of ['queryBar','dock'])observer.observe($(id));
  window.visualViewport?.addEventListener('resize',resize);
  window.visualViewport?.addEventListener('scroll',resize);
  restoreQuery();
}
function changeMode(ai){
  searchView.ai=ai;paintMode();$('queryInput').focus({preventScroll:true});
}
function paintMode(){
  const ai=!!searchView.ai,one=$('queryScope').value==='one';
  $('keyword').setAttribute('aria-pressed',!ai);
  $('askAI').setAttribute('aria-pressed',ai);
  $('queryModel').hidden=!ai;
  $('queryScope').disabled=!note;
  $('queryScope').options[0].hidden=!note;
  $('queryScope').options[0].textContent=PARTS.includes(note?.page)?t('ノート全体'):t('このノート');
  $('queryInput').placeholder=ai?(one?t('このノートについて質問する…'):t('全ノートについて質問する…')):t('会話記録の言葉を検索…');
  $('queryInput').required=ai||!$('queryDate').value;
  $('dayPick').setAttribute('aria-pressed',!!$('queryDate').value);
}
function rememberQuery(){
  Object.assign(searchView,{query:$('queryInput').value,date:$('queryDate').value,scope:$('queryScope').value});
}
function restoreQuery(){
  const v=searchView;
  $('queryInput').value=v.query||'';
  $('queryScope').value=v.scope;
  $('queryDate').value=v.date||'';
  $('queryDay').hidden=!v.date;
  (note?$('reader'):document.body).append($('queryBar'));
  $('toMatches').hidden=!v.result;
  paintMode();paintModels();
}
function enterSearch(){
  rememberQuery();
  searchView={scope:'one',model:librarySearch.model,ai:librarySearch.ai};
  restoreQuery();
}
function leaveSearch(){
  if($('results').open)closeResults();
  searchView=librarySearch;
  restoreQuery();
  if(searchView.returning){
    searchView.returning=false;
    showResults();
  }
}
function paintModels(){
  const models=settings?.models||[],box=$('queryModel');
  const model=searchView.model||settings?.defaultModel;
  const tag=JSON.stringify([lang,models]);
  if(box.dataset.tag!==tag){
    box.dataset.tag=tag;
    box.replaceChildren(...models.map(m=>new Option(m,m)));
    if(!models.length)box.add(new Option(t('AI未設定'),''));
  }
  box.disabled=!models.length;
  box.value=models.includes(model)?model:models[0]||'';
  box.title=box.value;
}
function updateSearch(rows){
  $('queryBar').hidden=!note&&!rows.some(j=>j.hasText);
  paintModels();
  for(const v of new Set([librarySearch,searchView])){
    if(!v.result?.hits?.some(h=>{
      const j=rows.find(j=>j.id===h.id);
      return !j?.hasText||j.state==='deleting'||(j.version||'0')!==h.version||j.name!==h.name||(j.transcribed??null)!==h.transcribed;
    }))continue;
    v.result={error:changedText()};
    if(v===searchView&&$('results').open)drawResults();
  }
}
function showResults(){
  if(note)hush();
  const box=$('results');
  if(!box.open)box.showModal();
  box.append($('queryBar'));
  drawResults();
  box.scrollTop=searchView.top||0;
}
function stopQuery(){
  const q=activeQuery;
  activeQuery=null;
  if(q?.key)api('/questions/'+q.key,'DELETE').catch(()=>{});
}
function closeResults(){
  searchView.top=$('results').scrollTop;
  if(activeQuery){searchView.result=null;$('toMatches').hidden=true}
  stopQuery();
  $('results').close();
  $('matches').replaceChildren();
  $('resultTitle').textContent=$('queryStatus').textContent='';
  (note?$('reader'):document.body).append($('queryBar'));
}
function fallback(){
  closeResults();changeMode(false);
}
function drawResults(){
  const v=searchView,r=v.result||{},q=v.sent||v;
  $('resultScope').textContent=[q.ai?q.model||t('AIに質問'):t('検索'),scopeName(q.scope),q.date].filter(Boolean).join('　/　');
  $('resultTitle').textContent=q.query||q.date;
  const status=$('queryStatus'),list=$('matches');
  list.replaceChildren();status.replaceChildren();
  if(r.error)status.append(r.error);
  if(r.state==='heavy'){
    status.append(t('このモデルはメモリの使用量が多く、時間がかかる場合があります。'));
    const light=settings.models.find(m=>!settings.heavyModels.includes(m));
    if(light)status.append(button(t('軽いモデルに変更'),'','',()=>{
      $('queryModel').value=searchView.model=light;runQuery();
    }));
    status.append(button(t('このまま実行'),'','primary',()=>runQuery(true)));
  }
  if(r.state==='unavailable'||r.state==='failed'){
    status.append(t('ローカルAIが回答できませんでした。Ollamaとモデルを確認してください。'));
    if(!away)status.append(button(t('AIの設定'),'gearIcon','',()=>openLlm()));
  }
  if(r.state==='changed')status.append(changedText());
  if(r.state==='running'){
    status.append(q.ai?t('ローカルAIに質問中…'):t('検索中…'),button(t('中止'),'','',()=>closeResults()));
  }
  if(['heavy','failed','unavailable'].includes(r.state))status.append(button(t('通常検索に切り替え'),'search','',fallback));
  if(!r.hits)return;
  if(!r.hits.length){
    status.append(t('該当する発言が見つかりませんでした。'));
    if(q.scope==='one')status.append(button(t('全ノートから探す'),'search','',()=>{$('queryScope').value='all';paintMode();runQuery()}));
    return;
  }
  if(r.answer)status.append(node('p','answer',r.answer),node('small','',t('ローカルAIの回答です。大切な点は録音で確認してください。')));
  if(r.state==='unsupported')status.append(t('関連する発言からは回答を確認できません。'));
  const label=r.answer?t('根拠の発言'):q.ai?t('関連する発言'):t('検索結果');
  list.append(node('h3','',label+'　'+(q.ai?r.hits.length:r.count)+t('件')));
  for(const hit of r.hits)list.append(hitRow(hit,q));
  if(!q.ai&&r.hits.length<r.count)list.append(button(t('さらに表示'),'','',()=>runQuery(false,r.hits.length)));
}
function hitRow(h,q){
  const el=node('section','matchRow');
  const meta=[new Date((h.recorded||h.created)*1000).toLocaleString(locale,{dateStyle:'medium',timeStyle:'short'}),
    !h.recorded?t('受付日時'):h.guess?t('（日付は推定）'):'',
    h.speaker?h.speaker+(h.renamed?t('（手入力）'):t('（推定）')):'',h.edited?t('編集済み'):'',h.unsure?t('誤認識の可能性'):'',
    h.source?t('元の録音 ')+h.source.number+'　'+timestamp(h.source.seconds):''];
  el.append(node('h4','',bareName(h.name)),node('small','',meta.filter(Boolean).join('　')));
  const quote=node('p','quote',h.text);
  const at=h.text.toLowerCase().indexOf(q.query.toLowerCase());
  if(!q.ai&&q.query&&at>=0)quote.replaceChildren(h.text.slice(0,at),node('mark','',h.text.slice(at,at+q.query.length)),h.text.slice(at+q.query.length));
  const before=node('p','context',h.before),after=node('p','context',h.after);
  before.hidden=after.hidden=true;
  el.append(before,quote,after);
  const play=button(timestamp(h.start),'go','',()=>visitHit(h,true));
  play.disabled=!latest.items.find(j=>j.id===h.id)?.hasAudio&&!localAudio.forPlayback(h.id);
  const more=button(t('前後の会話'),'','',()=>{
    before.hidden=after.hidden=!before.hidden;
    more.setAttribute('aria-expanded',!before.hidden);
  });
  more.hidden=!h.before&&!h.after;
  more.setAttribute('aria-expanded',false);
  const cite=button(t('引用IDをコピー'),'','',async()=>{
    try{
      await copyText(h.citation);
      cite.textContent=t('コピー済み');
      setTimeout(()=>cite.textContent=t('引用IDをコピー'),1800);
    }catch{
      const id=node('input','');
      id.readOnly=true;id.value=h.citation;
      cite.replaceWith(id);id.select();
    }
  });
  el.append(play,more,button(t('全文で見る'),'','',()=>visitHit(h,false)),cite);
  return el;
}
async function runQuery(force=false,offset=0){
  const n=note;
  if(n&&(!await n.flush()||note!==n))return;
  stopQuery();
  const v=searchView,old=v.result;
  rememberQuery();
  const sent=offset?v.sent:{query:v.query.trim(),scope:v.scope,date:v.date,ai:v.ai,model:$('queryModel').value};
  if(!sent.query&&(sent.ai||!sent.date))return $('queryInput').focus({preventScroll:true});
  v.sent=sent;v.top=offset?$('results').scrollTop:0;
  const q=activeQuery={};
  const data={query:sent.query};
  if(sent.scope==='one')data.id=note.job.id;
  if(sent.date)data.date=sent.date;
  v.result={state:'running'};
  $('queryInput').blur();showResults();
  try{
    if(!sent.ai){
      const r=await api('/search','POST',JSON.stringify({...data,offset}));
      if(offset)r.hits=old.hits.concat(r.hits);
      if(activeQuery===q)v.result=r;
    }else if(!sent.model)v.result={state:'unavailable'};
    else if(!force&&settings.heavyModels?.includes(sent.model))v.result={state:'heavy'};
    else{
      const {key}=await api('/questions','POST',JSON.stringify({...data,model:sent.model}));
      if(activeQuery!==q)return void api('/questions/'+key,'DELETE').catch(()=>{});
      q.key=key;
      while(activeQuery===q){
        const r=await api('/questions/'+key);
        if(activeQuery!==q)return;
        if(r.state!=='running'){v.result=r;break}
        await new Promise(done=>setTimeout(done,650));
      }
    }
  }catch(e){
    if(activeQuery!==q)return;
    v.result=e.code===422?{state:'unavailable'}:{error:e.code===409&&sent.ai?t('ほかの質問に回答中です。しばらくしてからお試しください。'):problem(e)};
  }finally{
    if(activeQuery===q){
      stopQuery();drawResults();$('results').scrollTop=v.top;
    }
  }
}
async function visitHit(hit,play){
  const j=latest.items.find(j=>j.id===hit.id);
  if(!j?.hasText)return;
  closeResults();
  if(note&&note.job.id!==j.id){
    rememberQuery();
    const from={...searchView,returning:false};
    const closed=new Promise(done=>$('reader').addEventListener('close',done,{once:true}));
    if(!await closeNote())return;
    Object.assign(librarySearch,from);
    await closed;
    if($('results').open)closeResults();
  }
  if(!note){
    await openNote(j);
    librarySearch.returning=true;
  }else $('toMatches').hidden=false;
  if(!note||note.job.id!==hit.id||note.version!==hit.version||note.parts[hit.index]?.start!==hit.start||note.dirty.size)return message(changedText());
  jumpToSpeech(hit.index,play);
}
function jumpToSpeech(i,play){
  selectTab('text');
  const row=note.rows[i];
  if(!row)return;
  note.match?.classList.remove('matched');
  note.match=row.section;note.match.classList.add('matched');
  // 「全文で見る」では再生位置を動かさない。検索の目印と、再生中の発言は別々にする。
  note.flow=false;
  selectRow(-1);
  row.section.scrollIntoView({block:'center'});
  if(play){
    note.flow=true;goTo(Math.max(0,row.part.start-3));
    $('reviewAudio').play().catch(e=>{if(e.name!=='AbortError')message(t('音声を再生できません。'))});
  }
}
