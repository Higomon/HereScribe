// 絵だけのボタンと機器の絵に、マウスを載せるか Tab で選ぶと、名前を出す。
{
  const tip=document.createElement('div');
  tip.id='tip';tip.popover='manual';tip.setAttribute('aria-hidden','true');document.body.append(tip);
  let on=null,held='';
  const hide=()=>{
    if(!on)return;
    if(held&&!on.title)on.title=held;
    on=null;held='';if(tip.matches(':popover-open'))tip.hidePopover();
  };
  const show=(target,only)=>{
    const box=target.closest?.(only||'[data-tip],button');
    if(box===on)return;
    hide();
    if(!box||!box.dataset.tip&&box.innerText.trim())return;
    const text=box.dataset.tip||box.title||box.getAttribute('aria-label');
    if(!text)return;
    // 同じ名前が、OS の吹き出しでも出ないようにする。離れたら戻す。
    on=box;held=box.title||'';if(held)box.removeAttribute('title');
    tip.textContent=text;tip.showPopover();
    const at=box.getBoundingClientRect(),size=tip.getBoundingClientRect();
    const below=at.bottom+8+size.height<innerHeight;
    tip.style.left=Math.max(8,Math.min(innerWidth-size.width-8,at.left+at.width/2-size.width/2))+'px';
    tip.style.top=(below?at.bottom+8:at.top-size.height-8)+'px';
  };
  addEventListener('pointerover',e=>{if(e.pointerType==='mouse')show(e.target)});
  addEventListener('focusin',e=>{if(e.target.matches('button:focus-visible'))show(e.target,'button')});
  for(const name of ['pointerdown','keydown','focusout','blur'])addEventListener(name,hide,true);
  addEventListener('scroll',hide,true);
  document.documentElement.addEventListener('pointerleave',hide);
}
