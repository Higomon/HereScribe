"""文字起こしの採点。本文は表示せず、数字だけを出す（詳しい表示では、録音の中の時刻も出す）。

    python evaluation/score.py 正解.txt 文字起こし.txt [ja|en]

正解の ［ ］ は注記、／ は発言の切り替わり、[0:00:00] だけの行は時刻として扱う。
"""
import sys,re,unicodedata,json,ctypes as C
import numpy as np
cf=C.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
class R(C.Structure): _fields_=[('l',C.c_long),('n',C.c_long)]
V=C.c_void_p
def fn(n,r,*a): f=getattr(cf,n); f.restype=r; f.argtypes=a; return f
mk=fn('CFStringCreateWithCharacters',V,V,C.c_char_p,C.c_long); rel=fn('CFRelease',None,V)
loc=fn('CFLocaleCreate',V,V,V); tk=fn('CFStringTokenizerCreate',V,V,V,R,C.c_ulong,V); adv=fn('CFStringTokenizerAdvanceToNextToken',C.c_ulong,V)
rng=fn('CFStringTokenizerGetCurrentTokenRange',R,V); att=fn('CFStringTokenizerCopyCurrentTokenAttribute',V,V,C.c_ulong)
ln=fn('CFStringGetLength',C.c_long,V); gc=fn('CFStringGetCharacters',None,V,R,V)
def cs(s): b=s.encode('utf-16-le'); return mk(None,b,len(b)//2)
def st(r):
    n=ln(r); b=(C.c_uint16*n)(); gc(r,R(0,n),b); return bytes(b).decode('utf-16-le')
JA=loc(None,cs('ja'))
def reading(s):
    """macOS の辞書で読み（ローマ字）にする。表記の違い（漢字・かな）を除くため。"""
    b=s.encode('utf-16-le'); r=cs(s); t=tk(None,r,R(0,len(b)//2),0,JA); out=[]
    while adv(t):
        g=rng(t); a=att(t,1<<16)
        if a: out.append(st(a)); rel(a)
        else: out.append(b[g.l*2:(g.l+g.n)*2].decode('utf-16-le'))
    rel(t); rel(r)
    x=unicodedata.normalize('NFD',''.join(out).lower())
    x=re.sub(r'(.)\u0304',r'\1',x)   # 長音の有無は数えない
    return re.sub(r'[^a-z0-9]','',x)
K={c:i for i,c in enumerate('〇一二三四五六七八九')}
def num(m):
    s=m[0]
    if not re.search('[十百千万]',s): return ''.join(str(K[c]) for c in s) if len(s)>1 else s
    tot=sec=cur=0
    for c in s:
        if c in K: cur=cur*10+K[c]
        elif c=='万': tot+=(sec+cur or 1)*10000; sec=cur=0
        else: sec+=(cur or 1)*{'十':10,'百':100,'千':1000}[c]; cur=0
    return str(tot+sec+cur)
FILL=re.compile(r'(?:(?<=[、。／\s])|^)(?:え[ーえ]*っ?と?|あ[ーあ]+|あの[ーう]*|えっと[ーね]*|う[ーう]*ん|んー*|まあ?|その[ー]+|そのー|は[ーあ]+|ええ|はい|うん)(?=[、。／\s]|$)',re.M)
def norm(s,loose):
    s=unicodedata.normalize('NFKC',s)
    if loose:
        for _ in range(3): s=FILL.sub('',s)
        s=re.sub('[〇一二三四五六七八九十百千万]{2,}',num,s)
    return ''.join(c for c in s.lower() if unicodedata.category(c)[0] in 'LN' or c in '%ー')
def align(a,b,band=3500):
    """帯つき編集距離。操作列を返す（0一致 1置換 2脱落 3余分）。"""
    a=np.array([ord(c) for c in a],np.int32); b=np.array([ord(c) for c in b],np.int32); n,m=len(a),len(b)
    band=max(band,abs(n-m)+500); W=2*band+1; big=10**8
    lo=[round(i*m/max(n,1))-band for i in range(n+1)]
    J=np.arange(W); j=lo[0]+J; prev=np.where((j>=0)&(j<=m),j,big); T=np.empty((n+1,W),np.uint8); T[0]=3
    pad=np.concatenate([np.full(1,-1,np.int32),b])
    for i in range(1,n+1):
        d=lo[i]-lo[i-1]; j=lo[i]+J; ok=(j>=0)&(j<=m)
        q=np.full(W+d+1,big); q[1:1+W]=prev       # q[k]=prev[k-1]
        up=q[1+d:1+d+W] if d else prev; up=np.concatenate([up,np.full(W-len(up),big)])+1
        dg=q[d:d+W]; ch=pad[np.clip(j,0,m)]; eq=(ch==a[i-1])&(j>=1)
        dg=np.where(j>=1,dg+~eq,big)
        c=np.where(ok,np.minimum(up,dg),big); run=np.minimum.accumulate(c-J)+J
        T[i]=np.where(run<c,3,np.where(dg<=up,np.where(eq,0,1),2)); prev=np.where(ok,run,big)
    ops=[]; i,j=n,m
    while i or j:
        t=T[i,j-lo[i]] if i else 3
        ops.append(int(t)); 
        if t in(0,1): i-=1;j-=1
        elif t==2: i-=1
        else: j-=1
    return ops[::-1]
def rate(ops):
    c=[ops.count(k) for k in range(4)]; n=c[0]+c[1]+c[2]
    return dict(n=n,cer=round(100*(c[1]+c[2]+c[3])/n,2),sub=round(100*c[1]/n,2),drop=round(100*c[2]/n,2),extra=round(100*c[3]/n,2))
def ref(path):
    t=open(path,encoding='utf-8-sig').read(); p=re.split(r'^\[(\d+):(\d\d):(\d\d)[.\d]*\].*$',t,flags=re.M)
    return [(int(p[k])*3600+int(p[k+1])*60+int(p[k+2]),re.sub(r'［[^］]*］','',p[k+3])) for k in range(1,len(p),4)],t
def score(segs,hyp,label,detail=False):
    full='\n'.join(x for _,x in segs)
    s=rate(align(norm(full,False),norm(hyp,False))); l=rate(align(norm(full,True),norm(hyp,True)))
    f=lambda x:re.sub(r'\s','',re.sub('[〇一二三四五六七八九十百千万]{2,}',num,_fill(x)))
    r=rate(align(reading(f(full)),reading(f(hyp)),6000))
    print(label,'| 表記どおり',s,'| つなぎ語と数字をそろえる',l,'| 読み',r,flush=True)
    if detail:
        own=[]; 
        for t,x in segs: own+= [t]*len(norm(x,True))
        ops=align(norm(full,True),norm(hyp,True)); i=0; run=None; L={}; per={}
        for o in ops+[0]:
            t=own[min(i,len(own)-1)]; e=per.setdefault(t,[0,0]); e[0]+=o!=0; e[1]+=o!=3
            if o in(2,3):
                if run and run[0]==o: run[2]+=1
                else:
                    if run and run[2]>=15: L.setdefault(run[0],[]).append(run[1:])
                    run=[o,t,1]
            else:
                if run and run[2]>=15: L.setdefault(run[0],[]).append(run[1:])
                run=None
            if o!=3:i+=1
        h=lambda t:f'{t//3600}:{t//60%60:02d}:{t%60:02d}'
        for o,nm in((2,'15字以上の連続した脱落'),(3,'15字以上の連続した余分')):
            v=sorted(L.get(o,[]),key=lambda x:-x[1]); print(nm,len(v),'か所',sum(x[1] for x in v),'字', [(h(t),n) for t,n in v[:8]])
        w=sorted(((e/n,t,n) for t,(e,n) in per.items() if n>=40),reverse=True); q=[x[0] for x in w]
        if q: print('区間ごとの誤り率 中央値',round(100*q[len(q)//2],1),'悪い順',[(h(t),round(100*x)) for x,t,n in w[:8]])
        A=lambda x:re.findall(r'\d+',unicodedata.normalize('NFKC',re.sub('[〇一二三四五六七八九十百千万]{2,}',num,x)))
        from collections import Counter
        a,b=Counter(A(full)),Counter(A(hyp)); print('数字 正解',sum(a.values()),'一致',sum((a&b).values()),'余分',sum((b-a).values()))
def _fill(x):
    x=unicodedata.normalize('NFKC',x)
    for _ in range(3): x=FILL.sub('',x)
    return x


def words(s):
    """英語の単語。大文字・小文字と記号の違いは数えない。"""
    s=unicodedata.normalize('NFKC',s).lower().replace("\u2019","'")
    return re.sub(r"[^a-z0-9']+",' ',re.sub(r'(?<=\d),(?=\d)','',s)).split()
def wer(reference,hypothesis):
    a,b=words(reference),words(hypothesis); ids={w:i for i,w in enumerate(sorted(set(a+b)),1)}
    return rate(align([chr(ids[w]) for w in a],[chr(ids[w]) for w in b]))
def cer(reference,hypothesis):
    """（表記どおり、つなぎ語と数字をそろえたもの、読み）"""
    f=lambda x:re.sub(r'\s','',re.sub('[〇一二三四五六七八九十百千万]{2,}',num,_fill(x)))
    return (rate(align(norm(reference,False),norm(hypothesis,False))),rate(align(norm(reference,True),norm(hypothesis,True))),
            rate(align(reading(f(reference)),reading(f(hypothesis)),6000)))


def body(path):
    text=open(path,encoding='utf-8-sig').read().split('\n―――')[0]
    p=re.split(r'^\[\d+:\d\d:\d\d[.\d]*\].*$',text,flags=re.M)
    return re.sub(r'［[^］]*］','','\n'.join(p[1:] if len(p)>1 else p))


if __name__=='__main__':
    a,b=body(sys.argv[1]),body(sys.argv[2])
    if sys.argv[3:]==['en']: print('単語の誤り率',wer(a,b))
    else:
        for name,value in zip(('表記どおり','つなぎ語と数字をそろえる','読み'),cer(a,b)): print(name,value)
