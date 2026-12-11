window.__ModuleLoader__.load({
  id: '@yeehe/dsh-mascot',
  factory(require) {
    const React = require('react')
    const {createElement:h, useRef, useEffect} = React
    const assetBase = 'plugins/@yeehe/dsh-mascot/assets/'
    const markURL = assetBase + 'bird-8a7b8b2d4392.png'
    const reduced = matchMedia('(prefers-reduced-motion: reduce)')
    const origin = {x:102,y:619}
    const nowSec = () => performance.now()/1000
    const bound = (n,min,max) => Math.max(min,Math.min(max,n))
    // Poses share one face layout, in sprite pixels. The pivot also anchors landing.
    const birdInk={r:'#e45963',w:'#b43e50',i:'#502938',p:'#fff0e4',y:'#ffcc70',gold:'#db934b',cheek:'#ffb6ab',wing:'#ca4b57',edge:'#913747',feather:'#ef7479',lit:'#f57879'};
    const pivot={x:21,y:24};
    const flightFrames=new Map();
    function stamp(g,x,y,pattern,ink) {
     g.fillStyle=ink;
     pattern.forEach((row,dy)=>{for(let dx=0;dx<row.length;dx++)if(row[dx]==='#')g.fillRect(x+dx,y+dy,1,1)});
    }
    function birdFrame(look,flap,fold) {
     const key=[look,flap,fold].join('-');
     if(flightFrames.has(key))return flightFrames.get(key);
     const c=document.createElement('canvas');c.width=48;c.height=43;
     const g=c.getContext('2d');
     const mark=(x,y,pattern,color)=>stamp(g,x,y,pattern,birdInk[color]);
     const strip=(x,y,w,h,color)=>{g.fillStyle=birdInk[color];g.fillRect(x,y,w,h)};
     // Gold bobble, folded out of the way on impact.
     if(fold)mark(32,14,['..###','.#####','..###'],'y');
     else{
      mark(21,5,['....##','...##','..##','.##','##'],'p');
      mark(24,1,['.####.','######','######','######','.####.'],'gold');
      mark(24,1,['.####.','#####.','####..','.##...'],'y');
     }
     mark(12,35,['..##.......##','..##.......##','.###......###','###......###'],'y');
     // Back wing projects just beyond the far cheek.
     const far=[
      [2,25,['...###','..####','.#####','#####.','.###..']],
      [1,24,['##...##','#######','.######','...###']],
      [1,21,['##','####','.#####','..#####','...####']]
     ][flap];
     mark(...far,'w');
     // Intersect each pixel row with the same ellipse, preserving the round belly in every pose.
     const cx=21,cy=23.5,rx=18,ry=13.5;
     for(let y=10;y<37;y++){
      const dy=(y+.5-cy)/ry;
      const reach=rx*Math.sqrt(1-dy*dy);
      const left=Math.ceil(cx-reach-.5),right=Math.floor(cx+reach-.5);
      strip(left,y,right-left+1,1,'r');
      if(y>=26){
       const litY=(y+.5-21)/ry;
       const lightEdge=litY>=1?left-1:Math.floor(cx-1+rx*Math.sqrt(1-litY*litY)-.5);
       const start=Math.max(left,lightEdge+1);
       if(start<=right)strip(start,y,right-start+1,1,'w');
      }
     }
     mark(12,12,['...####','###....'],'lit');

     // The near ear is an oval in three-quarter view.
     mark(27,15,['...#####..','..#######.','.#########','.#########','##########','##########','##########',
     '##########','##########','.#########','.########.','..#######.','...#####..'],'p');
     mark(30,18,['#...#','#...#','#...#','#####','#...#','#...#','#...#'],'w');
     const faces={
      calm:[['.##.','####','#..#'],['.##.','####','#..#']],
      happy:[['.##.','####','#..#'],['.###.','##.##','#...#']],
      blink:[['###'],['####']],
      effort:[['##.','.##','..#','.##','##.'],['.##','##.','#..','##.','.##']],
      wide:[['.##.','#..#','#..#','.##.'],['.##.','#..#','#..#','.##.']],
      dizzy:[['.###.','#...#','#.#.#','#..##','.##..'],['.###.','#...#','#.#.#','#..##','.##..']]
     };
     const eyes=faces[look],eyeLine=20;
     const eyeCenters=[10,22];
     eyes.forEach((pattern,i)=>{
      const w=Math.max(...pattern.map(row=>row.length));
      mark(eyeCenters[i]-Math.floor(w/2),eyeLine-Math.floor(pattern.length/2),pattern,'i');
     });
     mark(7,23,['.##.','####','.##.'],'cheek');mark(20,23,['.###.','#####','.###.'],'cheek');
     const beakX=(eyeCenters[0]+eyeCenters[1])/2;
     mark(beakX-2,22,['..#..','.###.','#####','.###.','..#..'],'gold');
     mark(beakX-2,22,['..#..','.###.','#####'],'y');
     // The wing hinges below the ear and clears both eyes at full extension.
     const wings=[
      [25,26,['..####','.######','########','#########','.#########','..#########','...########','.....#######','.......####']],
      [25,26,['...........#####','......###########','...###############','.################',
               '################','.############','...#######']],
      [26,18,['..............###','............#####','...........######','.........#######',
               '.......#########','.....##########','...###########','..##########',
               '.##########','#########','#######','.####']]
     ];
     const [wx,wy,wing]=wings[flap];
     mark(wx,wy,wing,'wing');
     // A single stepped lower edge separates the folded wing from the berry-coloured belly.
     for(let row=2;row<wing.length;row++)for(let col=0;col<wing[row].length;col++){
      if(wing[row][col]==='#'&&wing[row+1]?.[col]!=='#')strip(wx+col,wy+row,1,1,'edge');
     }
     if(flap===0)mark(wx+1,wy+1,['.###','##..'],'feather');

     const rgba=g.getImageData(0,0,c.width,c.height).data,outline=[];
     for(let y=0;y<c.height;y++){
      let first=c.width,last=-1;
      for(let x=0;x<c.width;x++)if(rgba[(y*c.width+x)*4+3]){first=Math.min(first,x);last=x}
      if(last>=0)for(const edge of [first,last+1])outline.push([edge-pivot.x,y-pivot.y],[edge-pivot.x,y+1-pivot.y]);
     }
     const frame={art:c,outline};flightFrames.set(key,frame);return frame;
    }

    const limit=x=>Math.max(0,Math.min(1,x)),tau=Math.PI*2;
    function ramp(t,a,b){const u=limit((t-a)/(b-a));return u*u*(3-2*u)}
    function pulse(t,a,b){return t<a||t>b?0:Math.sin(Math.PI*(t-a)/(b-a))**2}
    function rotatePart(g,layer,x,y,angle){
     g.save();g.translate(x,y);g.rotate(angle);g.translate(-x,-y);g.drawImage(layer,origin.x,origin.y);g.restore()
    }

    const floor=210,impact=4.34,duration=7.55;
    function pose(t,exitHeight,idle=false){
     const breathe=idle?Math.sin(t*tau/2.8):0;
     const squat=pulse(t,.20,1.22),squish=pulse(t,impact,impact+.17);
     const recover=ramp(t,5.48,6.82),struggle=pulse(t,5.44,5.95);
     const bobble=Math.sin((t-4.56)*14)*pulse(t,4.56,5.65);
     let angle=-.08*squat-.15*pulse(t,1.22,3.15);
     let height=exitHeight*(.24*ramp(t,1.17,1.72)-.045*ramp(t,1.72,1.91)+.40*ramp(t,1.87,2.46)-.035*ramp(t,2.46,2.59)+.44*ramp(t,2.56,3.16));
     if(t>=3.16){const drop=limit((t-3.40)/(impact-3.40));height=exitHeight*(1-drop*drop);
      angle=-Math.PI*ramp(t,3.02,3.85);
      if(t>=impact){height=13*pulse(t,impact+.10,impact+.42);angle=-Math.PI+.42*ramp(t,impact+.12,4.88)+.065*bobble-.18*struggle+
        (Math.PI-.42)*recover+.10*pulse(t,6.75,7.13)-.035*pulse(t,7.08,7.45)}
     }
     const effort=ramp(t,.18,.63)*(1-ramp(t,3.14,3.48));
     const flaps=effort*(.34+1.30*(.5+.5*Math.cos(tau*(2.5*t+.07*t*t))));
     const prop=.85*struggle+1.45*pulse(t,5.81,6.70);
     return {height,angle,stroke:flaps+prop+.48*pulse(t,3.5,impact),strain:effort,
      dizzy:ramp(t,impact+.09,impact+.30)*(1-ramp(t,6.57,7.07)),surprise:ramp(t,3.22,3.56)*(1-ramp(t,impact,impact+.12)),
      fold:ramp(t,3.46,4.16)*(1-ramp(t,6.30,6.95)),sx:1+.095*squat+.15*squish-.009*breathe,
      sy:1-.13*squat-.17*squish+.020*breathe,
      x:260-26*ramp(t,1.16,3.10)+53*ramp(t,3.16,impact)-27*recover-5*struggle}
    }
    function stars(g,x,y,t){
     g.fillStyle=birdInk.y;
     for(let i=0;i<3;i++){
      const a=t*3+i*tau/3,px=2*Math.round((x+Math.cos(a)*21)/2),py=2*Math.round((y+Math.sin(a)*4)/2);
      g.fillRect(px-2,py,6,2);g.fillRect(px,py-2,2,6);
     }
    }

    function scene(g,t,top,idle,follow=null,landing=0){
     const p=pose(idle?0:t,floor-top+48);if(idle){const b=Math.sin(t*tau/2.8);p.sx=1-.009*b;p.sy=1+.020*b}
     if(follow){
      const {mix,localX,positionTime}=follow;
      const exitPose=pose(Math.min(positionTime,3.14),floor-top+48);
      Object.assign(p,exitPose);
      p.strain*=1-mix;p.fold=0;p.dizzy=0;p.surprise=0;
      p.stroke=p.stroke*(1-mix)+mix*(.75+.57*Math.cos((t-2.17)*tau*1.2));
      p.angle=p.angle*(1-mix)+mix*(-.12+.035*Math.sin(t*2.4));
      p.x=p.x*(1-mix)+mix*(localX+8*Math.sin(positionTime*1.13));
     }
     const glide=ramp(landing,0,.87),touch=pulse(landing,.87,1);
     if(landing){
      p.x+=(260-p.x)*glide;p.angle=p.angle*(1-glide)+.09*pulse(landing,.15,.85);
      p.stroke*=1-ramp(landing,.48,.91);p.strain*=1-glide;
      p.sx=1+(p.sx-1)*(1-glide)+.045*touch;p.sy=1+(p.sy-1)*(1-glide)-.055*touch;
     }

     const look=p.dizzy>.4?'dizzy':p.surprise>.4?'wide':p.strain>.45?'effort':follow?.mix>.7?'happy':idle&&t%3.5>3.32?'blink':'calm';
     const frame=birdFrame(look,p.stroke>1.05?2:p.stroke>.47?1:0,p.fold>.55);
     const size=4,sn=Math.sin(p.angle),cs=Math.cos(p.angle);
     let bottom=-Infinity,highest=Infinity;
     for(const [x,y] of frame.outline){const v=x*sn+y*cs;bottom=Math.max(bottom,v);highest=Math.min(highest,v)}
     let cy=floor-p.height-size*p.sy*bottom;
     if(follow)cy=cy*(1-follow.mix)+(follow.localY+6*Math.sin(follow.positionTime*1.85))*follow.mix;
     if(landing)cy+=(floor-size*p.sy*bottom-cy)*glide-10*pulse(landing,.05,.65);
     g.save();g.translate(Math.round(p.x),Math.round(cy));g.scale(size*p.sx,size*p.sy);g.rotate(p.angle);
     g.imageSmoothingEnabled=false;g.drawImage(frame.art,-pivot.x,-pivot.y);g.restore();
     if(p.dizzy>.4)stars(g,p.x,cy+size*p.sy*highest-12,t);
    }

    // A short patch of ground anchors the feet on the otherwise transparent opening.
    function paintPerch(canvas) {
     const g=canvas.getContext('2d');
     g.clearRect(0,0,260,120);g.fillStyle='#65636b';g.fillRect(85,floor/2,88,1);
     g.fillStyle='#47464c';g.fillRect(80,floor/2,4,1);g.fillRect(175,floor/2,6,1);
     g.fillRect(93,floor/2+3,3,1);g.fillRect(100,floor/2+2,2,1);g.fillRect(159,floor/2+3,5,1);
    }

    // A ridge is a continuous strip of terrain, tiled at matching valley heights.
    function mountainStrip(points,folds,rock,light,trees=[]) {
     const c=document.createElement('canvas');c.width=points[points.length-1][0];c.height=92;
     const g=c.getContext('2d'),heights=new Uint8Array(c.width);
     for(let n=1;n<points.length;n++){
      const [a,ha]=points[n-1],[b,hb]=points[n];
      for(let x=a;x<b;x++)heights[x]=Math.round(ha+(hb-ha)*(x-a)/(b-a));
     }
     g.fillStyle=rock;
     for(let x=0;x<c.width;x++)g.fillRect(x,c.height-heights[x],1,heights[x]);
     // A broken facet descends from each dominant peak on the same sunlit side.
     g.fillStyle=light;
     for(const ridge of folds){
      for(let i=1;i<ridge.length;i++){
       const [a,va]=ridge[i-1],[b,vb]=ridge[i];
       for(let x=a;x<b;x++){
        const depth=Math.round(va+(vb-va)*(x-a)/(b-a));
        g.fillRect(x,c.height-heights[x],1,Math.min(depth,heights[x]));
       }
      }
     }
     for(const x of trees){
      const y=c.height-heights[x];stamp(g,x-2,y-6,['..#..','..#..','.###.','.###.','#####','..#..'],rock);
     }
     return c;
    }
    const farPeaks=[[0,18],[15,22],[25,29],[32,27],[43,38],[48,38],[66,59],[75,68],[80,61],[85,58],[91,48],[95,51],[110,36],[118,38],[129,29],[140,32],[151,25],[165,33],[181,46],[189,45],[201,58],[208,62],[216,55],[222,52],[228,44],[234,45],[245,31],[255,27],[264,31],[272,28],[285,39],[295,47],[304,53],[309,49],[319,36],[325,37],[342,23],[354,18],[368,21],[384,18]];
    const nearPeaks=[[0,18],[13,21],[24,27],[29,26],[39,33],[46,31],[56,36],[64,35],[75,46],[86,51],[92,48],[103,45],[112,44],[125,35],[138,32],[147,27],[164,23],[181,25],[193,32],[204,34],[217,42],[226,45],[235,50],[244,48],[257,43],[273,33],[280,34],[296,25],[309,20],[323,18],[338,21],[349,20],[365,24],[384,18]];
    const ranges={
     far:mountainStrip(farPeaks,[[[48,0],[56,5],[62,4],[66,10],[70,7],[75,0]],[[178,0],[188,7],[195,5],[202,6],[208,0]],[[284,0],[293,5],[297,4],[304,0]]],'#45495c','#626577'),
     near:mountainStrip(nearPeaks,[[[58,0],[69,4],[77,5],[86,0]],[[207,0],[219,5],[228,4],[235,0]]],'#2e3241','#3a4050',[27,32,35,89,96,99,153,155,228,315])
    };
    const landscapeBuffer=document.createElement('canvas');
    function sky(target,w,h,time,blend){

     // Use the short side for portrait screens so the peaks never crowd the bird.
     const unit=Math.max(1,Math.round(Math.min(w,h)/255)),sw=w/unit,sh=h/unit;
     const bw=Math.ceil(sw),bh=Math.ceil(sh);
     if(landscapeBuffer.width!==bw||landscapeBuffer.height!==bh){landscapeBuffer.width=bw;landscapeBuffer.height=bh}
     const g=landscapeBuffer.getContext('2d');g.imageSmoothingEnabled=false;
     g.fillStyle='#1b1c23';g.fillRect(0,0,bw,bh);
     const wrap=(n,m)=>((n%m)+m)%m;
     function ridge(tile,base,speed,phase){
      const offset=wrap(Math.floor(time*speed)+phase,tile.width);
      for(let x=offset-tile.width;x<sw;x+=tile.width)g.drawImage(tile,x,base-tile.height);
      g.fillRect(0,base,Math.ceil(sw),Math.ceil(sh-base));
     }
     const cloud=['........###..........','.......#####.........','....#########........','..#############..##..','#####################'];
     for(let i=0;i<2;i++){
      const x=Math.floor(wrap(sw*(.22+i*.56)+time*2,sw+24)-18);
      stamp(g,x,Math.round(sh*(i?.30:.18)),cloud,'#585b6b');
     }
     g.fillStyle='#45495c';ridge(ranges.far,Math.round(sh*.94),3,-20);
     g.fillStyle='#2e3241';ridge(ranges.near,Math.ceil(sh),8,95);
     g.fillStyle='#777883';
     for(let i=0;i<5;i++){
      const x=Math.floor(wrap(sw*(.1+i*.371)+time*(32+i*2),sw+20)-10);
      g.fillRect(x,Math.floor(sh*(.24+(i*.153)%.39)),3+(i%3)*2,1);
     }
     target.save();target.globalAlpha=blend;target.imageSmoothingEnabled=false;
     target.drawImage(landscapeBuffer,0,0,bw*unit,bh*unit);target.restore();
    }

    // One visible animation loop per mounted surface. Reduced motion draws on state changes only.
    function animationClock(paint) {
      let id=0,last=0,disposed=false
      function tick(now) {
        id=0
        if(disposed||document.hidden)return
        const dt=last?Math.min((now-last)/1000,.12):0
        last=now
        paint(now,dt)
        if(!reduced.matches&&!disposed&&!id)id=requestAnimationFrame(tick)
      }
      function refresh() {
        cancelAnimationFrame(id);id=0;last=0
        if(!document.hidden&&!disposed)id=requestAnimationFrame(tick)
      }
      document.addEventListener('visibilitychange',refresh)
      reduced.addEventListener('change',refresh)
      refresh()
      return {refresh,dispose(){
        disposed=true;cancelAnimationFrame(id)
        document.removeEventListener('visibilitychange',refresh)
        reduced.removeEventListener('change',refresh)
      }}
    }


    const missKey='yeehe.mascot.missedReplays', maxMisses=4
    let missedReplays=0
    function saveMisses(count){
      missedReplays=count
      try{localStorage.setItem(missKey,String(count))}catch{/* Keep the count in memory. */}
    }
    function rollReplay(){
      try{
        const saved=localStorage.getItem(missKey),count=Number(saved)
        if(saved!==null&&Number.isInteger(count)&&count>=0)missedReplays=Math.min(count,maxMisses)
      }catch{/* Storage can be unavailable in a standalone preview. */}
      if(missedReplays>=maxMisses||Math.random()<1/3)return true
      saveMisses(missedReplays+1)
      return false
    }

    function mountFlight(root) {
      const flight=root.querySelector('[data-flight-sprite]'),ctx=flight.getContext('2d')
      const again=root.querySelector('.yh-flight-retry'),guide=root.querySelector('.yh-guide')
      function setGuide(state){
        if(!guide)return
        root.dataset.guide=state
        guide.inert=state!=='shown'
        guide.setAttribute('aria-hidden',String(guide.inert))
      }
      paintPerch(root.querySelector('[data-flight-ground]'))
      const overlay=document.createElement('canvas'),airCtx=overlay.getContext('2d')
      overlay.className='yh-flight-overlay'
      overlay.setAttribute('aria-hidden','true')
      const dialog=document.createElement('dialog')
      dialog.className='yh-flight-dialog';dialog.setAttribute('aria-label','小鸟飞行')
      const exitFlight=document.createElement('button')
      exitFlight.type='button';exitFlight.textContent='返回工作区'
      let active=false,egg=false,cruising=false,hasFlown=false,elapsed=0,idleTime=0,landingAt=null
      function enterCruise(){
        cruising=true;root.dataset.state='cruise';exitFlight.hidden=false
        again.hidden=true
        document.body.append(dialog);dialog.append(overlay,exitFlight)
        dialog.showModal();saveMisses(0);exitFlight.focus({preventScroll:true})
      }
    function drawIdle(t){
     ctx.setTransform(.5,0,0,.5,0,0);ctx.imageSmoothingEnabled=false;ctx.clearRect(0,0,520,240);scene(ctx,t,0,true)
    }
    function drawShot(t){
     const r=flight.getBoundingClientRect(),scale=r.width/520,dpr=1/Math.max(1,Math.round(2*scale));
     if(!scale)return;
     const w=Math.round(innerWidth*dpr),h=Math.round(innerHeight*dpr);
     if(overlay.width!==w||overlay.height!==h){overlay.width=w;overlay.height=h}
     airCtx.imageSmoothingEnabled=false;airCtx.setTransform(1,0,0,1,0,0);airCtx.clearRect(0,0,w,h);
     let follow=null;
     if(egg&&t>=2.17){
      if(!cruising)enterCruise()
      const positionTime=landingAt??t,mix=ramp(positionTime,2.17,3.14);
      const fade=landingAt===null?0:ramp((t-landingAt)/1.36,0,.86);
      airCtx.setTransform(dpr,0,0,dpr,0,0);sky(airCtx,innerWidth,innerHeight,t-2.17,mix*(1-fade));
      follow={mix,positionTime,localX:(innerWidth*.46-r.left)/scale,localY:(innerHeight*.46-r.top)/scale}
     }
     airCtx.setTransform(scale*dpr,0,0,scale*dpr,r.left*dpr,r.top*dpr);scene(airCtx,t,-r.top/scale,false,follow,landingAt===null?0:(t-landingAt)/1.36)
    }
      function finish(showGuide=true){
        const restore=cruising
        active=cruising=egg=false;landingAt=null
        overlay.remove()
        if(dialog.open)dialog.close()
        dialog.remove();flight.style.visibility=''
        again.hidden=reduced.matches;again.disabled=!hasFlown
        root.dataset.state='idle';idleTime=0;drawIdle(0)
        setGuide(showGuide?'shown':'hidden')
        if(restore&&root.isConnected&&!again.hidden)again.focus({preventScroll:true})
      }
      function play(manual){
        if(active||document.hidden||reduced.matches||!flight.getBoundingClientRect().width)return
        egg=manual&&hasFlown&&rollReplay()
        hasFlown=true;active=true;elapsed=0
        setGuide(manual?'burst':'hidden')
        root.dataset.state='takeoff'
        document.body.append(overlay);flight.style.visibility='hidden';again.disabled=true
        drawShot(0)
      }
      function replay(){play(true)}
      function land(){
        if(!cruising||landingAt!==null)return
        landingAt=elapsed;root.dataset.state='landing'
        exitFlight.hidden=true
      }
      function changeMotion(){if(reduced.matches)finish();again.hidden=reduced.matches}
      function cancel(event){event.preventDefault();land()}
      again.addEventListener('click',replay)
      exitFlight.addEventListener('click',land)
      dialog.addEventListener('cancel',cancel)
      reduced.addEventListener('change',changeMotion)
      finish(reduced.matches)
      const loop=animationClock((_now,dt)=>{
        if(!hasFlown&&!reduced.matches)play(false)
        if(active){
          elapsed+=dt
          if(root.dataset.guide==='burst'&&elapsed>.32)setGuide('hidden')
          if((!egg&&elapsed>=duration)||(landingAt!==null&&elapsed-landingAt>=1.36))finish()
          else drawShot(elapsed)
        }else{idleTime+=dt;drawIdle(reduced.matches?0:idleTime)}
      })
      return ()=>{
        loop.dispose();again.removeEventListener('click',replay)
        exitFlight.removeEventListener('click',land);dialog.removeEventListener('cancel',cancel)
        reduced.removeEventListener('change',changeMotion)
        overlay.remove();if(dialog.open)dialog.close();dialog.remove()
      }
    }
    const topics=[
      ['操作 memoQ','你可以怎么操作 memoQ？'],
      ['AI 翻译','在译禾小助手里怎么进行 AI 翻译？'],
      ['AI 审校','怎么进行 AI 审校，审完在哪里看结果？'],
      ['文件预处理','文件预处理能帮我做什么？怎么开始？'],
      ['Diff 对比','Diff 可以比对哪些内容？怎么看新增和删除？'],
      ['跨 Excel 检索与合并','怎么跨多个 Excel 搜索内容，或者把它们合并成一张表？'],
      ['飞书文件传输','怎么把文件发到飞书群？'],
      ['通用对话','我可以在通用对话里问你哪些事？'],
      ['文件处理','在通用对话里，你能怎么帮我处理本地文件？'],
    ]
    function fillQuestion(ctx,prompt){
      const main=Object.values(ctx.sessions.list.getSnapshot().byId).find(row=>row.retainedBy.mainView>0)
      const binding=main&&ctx.sessions.binding(main.id)
      if(!binding){
        ctx.uiWorkspace.startSession(undefined,{prompt,whenDraftExists:'append'})
        return
      }
      const hub=ctx.conversation.input,input=hub.for(binding.ctx)
      const {draft,occurrences}=input.state.getSnapshot()
      if(draft!==prompt&&!draft.endsWith('\n'+prompt)){
        const standalone=occurrences.length===0&&topics.some(([,question])=>draft===question)
        hub.requestDraftInitialization(binding,{prompt,whenDraftExists:standalone?'replace':'append'})
      }
      input.focus()
    }
    function Guide({onPick}){
      const bank=(items,side)=>h('span',{className:'yh-guide-bank '+side},items.map(([name,question],i)=>
        h('span',{className:'yh-guide-item',key:name,style:{'--delay':(45+i*40)+'ms'}},
          h('button',{type:'button',className:'yh-topic',onClick:()=>onPick(question)},name))))
      return h('span',{className:'yh-guide',role:'group','aria-label':'功能提问'},
        h('span',{className:'yh-guide-title'},'我能做什么？'),
        bank(topics.slice(0,4),'left'),bank(topics.slice(4),'right'))
    }
    let departing=null
    function Flight({home=false,onPick,sessionId}){

      const root=useRef(null)
      React.useLayoutEffect(()=>{
        const el=root.current.querySelector('[data-flight-sprite]')
        let position
        function capture(){
          const r=el.getBoundingClientRect()
          if(r.width&&r.height)position={x:r.left+r.width*.5,y:r.top+r.height*.56,size:r.width*.32}
        }
        capture()
        const resize=new ResizeObserver(capture);resize.observe(el)
        return ()=>{capture();resize.disconnect();if(position)departing={...position,sessionId,time:performance.now()}}
      },[sessionId])
      useEffect(()=>mountFlight(root.current),[])
      return h('span',{ref:root,className:'yh-flight','data-yh-flight':home?'home':'project'},
        h('canvas',{'data-flight-ground':'',width:260,height:120,'aria-hidden':true}),
        h('canvas',{'data-flight-sprite':'',width:260,height:120,role:'img','aria-label':'译禾小鸟'}),
        home&&h(Guide,{onPick}),
        h('button',{type:'button',className:'yh-flight-retry'},
          h('svg',{width:14,height:14,viewBox:'0 0 16 16',fill:'currentColor',shapeRendering:'crispEdges','aria-hidden':true,focusable:'false'},
            h('path',{d:'M1 2h2v3h1V4h2V3h5v1h2v2h1v2h1v3h-1v2h-2v1H7v-2h4v-1h1V9h1V8h-1V6h-2V5H7v1H5v1H4v1h3v2H1z'})),
          '再飞一次'))
    }


    let petArtPromise
    function loadPetArt() {
      if(petArtPromise)return petArtPromise
      const sheet=new Image();sheet.src=assetBase+'pet-4efa543c7ea1.png'
      petArtPromise=sheet.decode().then(()=>{
        const parts=Array.from({length:6},(_,i)=>{
          const c=document.createElement('canvas');c.width=448;c.height=503
          c.getContext('2d').drawImage(sheet,i*224,0,224,252,0,0,448,503)
          return c
        })
        const [body,antenna,far,near,...feet]=parts
        return {body,antenna,far,near,feet}
      }).catch(e=>{petArtPromise=undefined;throw e})
      return petArtPromise
    }
    function mountPet(pet,art,busy) {
      const pg=pet.getContext('2d')
      let working=busy.current(),taps=0,tapped=-100,landed=-100,completed=-100
      let fileDepth=0,lookX=0,lookY=0,lastFile=-100
      let winX=window.screenX,winY=window.screenY,tiltX=0,tiltY=0,lastMove=-100
      const life=new AbortController(),opts={signal:life.signal}
      const files=e=>Array.from(e.dataTransfer?.types||[]).includes('Files')
      function nudge(dx,dy) {
        tiltX=bound(tiltX*.7+bound(dx/20,-1,1)*.75,-1,1)
        tiltY=bound(tiltY*.7+bound(dy/20,-1,1)*.75,-1,1)
        lastMove=nowSec()
      }
      function followFile(e){
        const r=pet.getBoundingClientRect()
        lookX=bound((e.clientX-r.left-r.width/2)/190,-1,1)
        lookY=bound((e.clientY-r.top-r.height/2)/200,-1,1)
        lastFile=nowSec();if(reduced.matches)loop.refresh()
      }
    function petEye(x,y,size,mode,blink,gaze){
     pg.save();pg.translate(x,y);pg.scale(size,size);
     pg.strokeStyle=pg.fillStyle='#402026';pg.lineWidth=8;pg.lineCap='round';
     if(mode==='smile'||blink>.70){pg.beginPath();pg.moveTo(-16,3);pg.quadraticCurveTo(0,-16,16,3);pg.stroke()}
     else{
      const tall=mode==='wide'?14:mode==='work'?7:10;
      pg.beginPath();pg.ellipse(gaze*5,mode==='work'?5:0,8,Math.max(2,tall*(1-blink)),0,0,tau);pg.fill();
      if(mode==='wide'){pg.fillStyle='#fff4e6';pg.beginPath();pg.arc(gaze*5-2,-5,3.1,0,tau);pg.fill()}
     }
     pg.restore()
    }
    function twinkle(x,y,r){
     pg.beginPath();for(let i=0;i<8;i++){const a=i*Math.PI/4,d=i%2?r*.28:r;i?pg.lineTo(x+Math.cos(a)*d,y+Math.sin(a)*d):pg.moveTo(x+d,y)}pg.closePath();pg.fill()
    }
    let lastPet=0;
    function drawPet(now){
     const t=now/1000,dt=Math.min(.08,(now-lastPet)/1000);
     if(!reduced.matches&&dt<.030)return;
     lastPet=now;
     const dx=window.screenX-winX,dy=window.screenY-winY;
     winX=window.screenX;winY=window.screenY;
     if(dx||dy)nudge(dx,dy);
     if(document.hidden)return;
     const moveAge=t-lastMove,move=moveAge<.38?1:Math.exp(-10*(moveAge-.38));
     if(move<.015){tiltX=0;tiltY=0}
     const a=art,still=reduced.matches;
     const file=fileDepth>0&&t-lastFile<1.1;
     const mode=still?(working?'work':'idle'):move>.045?'move':file?'file':t-landed<.9?'catch':t-tapped<1.25?'tap':working?'work':t-completed<.9?'done':'idle';
     if(pet.dataset.state!==mode)pet.dataset.state=mode;
     const beat=still?0:t,travel=still?0:Math.sin(beat*13),breathe=Math.sin(beat*2.4);
     const idleCycle=beat%7.5,peek=pulse(idleCycle,1.4,3.1),preen=pulse(idleCycle,4.3,6.15);
     let x=0,lift=0,rot=0,sx=1-.018*breathe,sy=1+.043*breathe,far=.08,near=-.09,stem=Math.sin(beat*2.4-.45)*.085,eye='normal',gaze=0,step=0,spark=0;
     if(mode==='idle'){rot=.14*peek-.11*preen;near-=1.24*preen;far+=.25*peek;stem+=.24*peek;gaze=peek;eye=preen>.4?'smile':'normal'}
     if(mode==='move'){
      x=-tiltX*5*move;rot=-tiltX*.39*move;lift=(Math.abs(travel)*2-tiltY*2)*move;
      far+=move*(1.35+.42*travel);near-=move*(1.12-.48*travel);stem+=tiltX*.85*move;
      step=travel*move;eye='wide';gaze=-tiltX;sy-=Math.max(0,tiltY)*.11*move
     }
     if(mode==='file'){gaze=lookX;rot=lookX*.19;sy+=.06;stem+=lookX*.35;far=1.30-.17*lookY;near=-1.18-.15*Math.sin(beat*6);eye='wide';lift=1.4}
     if(mode==='tap'||mode==='done'||mode==='catch'){
      const u=Math.max(0,t-(mode==='tap'?tapped:mode==='done'?completed:landed));
      const jump=pulse(u,0,.50)+(mode==='tap'&&taps%2===0?.6*pulse(u,.50,.99):0);
      const settle=pulse(u,.45,.7);
      lift=jump*(mode==='catch'?4:10);sx+=.14*settle;sy-=.15*settle;
      near-=1.42*pulse(u,0,1.12)*(1+.28*Math.sin(u*19));far+=jump*.85;
      rot=.16*Math.sin(u*8)*pulse(u,0,1.2);stem-=jump*.50;eye='smile';spark=pulse(u,.05,.88)
     }
     if(mode==='work'){const key=still?0:Math.sin(beat*10);rot=-.15+.05*key;stem=.35+.14*key;near=-.57+.30*key;far=.67+.24*key;sy-=.085;eye='work'}
     if(still){x=lift=rot=stem=step=0;sx=sy=1;near=mode==='idle'?0:-.65;far=mode==='idle'?0:.55}
     pg.setTransform(2,0,0,2,0,0);pg.clearRect(0,0,96,90);
     pg.fillStyle='#100f1275';pg.beginPath();pg.ellipse(48,83,19-lift*.35,2.3,0,0,tau);pg.fill();
     pg.save();pg.translate(48+x,82-lift);pg.rotate(rot);pg.scale(.143*sx,.143*sy);pg.translate(-329,-1115);
     rotatePart(pg,a.far,194,946,far);
     for(let i=0;i<2;i++){pg.save();const stride=i===0?step:-step;pg.translate(9*stride,-24*Math.max(0,stride));pg.drawImage(a.feet[i],origin.x,origin.y);pg.restore()}
     rotatePart(pg,a.antenna,341,751,stem);pg.drawImage(a.body,origin.x,origin.y);
     const blink=still?0:pulse(beat%3.24,2.95,3.23);
     petEye(209,858,.78,eye,blink,gaze);petEye(337,852,1.05,eye,blink,gaze);
     if(mode==='work'){
      // Tilted handheld with a lit screen. The near wing taps its controls.
      pg.save();pg.translate(231,971);pg.rotate(.10);pg.fillStyle='#3a374a';pg.beginPath();pg.roundRect(-80,0,171,82,13);pg.fill();
      pg.fillStyle='#f3ccb3';pg.fillRect(-71,9,20,60);pg.fillRect(63,9,19,60);
      pg.fillStyle='#858ba0';pg.fillRect(-44,12,98,51);pg.fillStyle='#b5dfdc';pg.fillRect(-35,22,62,6);pg.fillRect(-35,36,39,5);pg.restore()
     }
     rotatePart(pg,a.near,387,954,near);pg.restore();
     if(spark>.02){pg.fillStyle='rgba(255,211,127,'+spark+')';twinkle(80,28-6*spark,3.5);twinkle(19,33-6*spark,2.2)}
    }
      const loop=animationClock(now=>drawPet(now))
      const stop=busy.subscribe(()=>{
        const next=busy.current()
        if(working&&!next)completed=nowSec()
        working=next;loop.refresh()
      })
      function clearDrag(){fileDepth=0;lastFile=-100;if(reduced.matches)loop.refresh()}
      document.addEventListener('dragenter',e=>{if(files(e)){fileDepth++;followFile(e)}},{capture:true,...opts})
      document.addEventListener('dragover',e=>{if(files(e)){fileDepth=Math.max(1,fileDepth);followFile(e)}},{capture:true,...opts})
      document.addEventListener('dragleave',()=>{fileDepth=Math.max(0,fileDepth-1);if(!fileDepth)clearDrag()},{capture:true,...opts})
      document.addEventListener('drop',e=>{if(files(e)){landed=nowSec();clearDrag()}},{capture:true,...opts})
      window.addEventListener('dragend',clearDrag,opts);window.addEventListener('blur',clearDrag,opts)
      pet.addEventListener('click',e=>{
        if(pet.closest('[data-sidebar-toggle]'))return
        e.stopPropagation();taps++;tapped=nowSec();loop.refresh()
      },opts)
      pet.dataset.ready='true'
      return ()=>{life.abort();stop();loop.dispose()}
    }
    function Pet({busy}){
      const element=useRef(null)
      useEffect(()=>{
        let live=true,dispose
        loadPetArt().then(art=>{if(live)dispose=mountPet(element.current,art,busy)}).catch(()=>{})
        return ()=>{live=false;dispose?.()}
      },[busy])
      return h('canvas',{ref:element,width:192,height:180,className:'yh-pet','data-yh-pet':'',title:'和译禾小鸟打招呼'})
    }

    function observeActivity(ctx) {
      const list=ctx.sessions.list
      const listeners=new Set()
      const life=new AbortController()
      let toolRunning=false,busy=false,retry
      function update(){
        const rows=list.getSnapshot().byId
        const next=toolRunning||Object.values(rows).some(row=>row.running)
        if(next===busy)return
        busy=next;for(const listener of listeners)listener()
      }
      const stop=list.subscribe(update)
      update()
      async function watch(){
        try{
          const reply=await ctx.connection.rpc.call('/api','yeehe/workbench',{op:'activity'},life.signal)
          if(life.signal.aborted)return
          if(!reply.ok||typeof reply.value?.running!=='boolean')throw Error('activity unavailable')
          toolRunning=reply.value.running;update()
        }catch{
          if(life.signal.aborted)return
          toolRunning=false;update()
        }
        // Leave no idle activity request open while the update coordinator
        // waits for admitted requests to finish.
        if(!life.signal.aborted)retry=setTimeout(watch,2500)
      }
      watch()
      return {current:()=>busy,subscribe(fn){listeners.add(fn);return ()=>listeners.delete(fn)},
        dispose(){life.abort();clearTimeout(retry);stop();listeners.clear()}}
    }
    const emptyView={phase:'idle',tasks:[],filesVersion:0,fallbackFiles:[]}
    function sessionViews(ctx){
      const entries=new Map()
      return id=>{
        if(entries.has(id))return entries.get(id)
        let snapshot=emptyView,life
        const listeners=new Set()
        const rpc=async(op,args,signal)=>{
          const r=await ctx.connection.rpc.call('/api','yeehe/workbench',{op,sessionId:id,...args},signal)
          if(!r.ok)throw Error(r.error.message)
          return r.value
        }
        async function watch(signal){
          let revision,fallbackVersion
          while(!signal.aborted){
            try{
              const v=await rpc('taskView',{revision},signal)
              if(signal.aborted)return
              if(v.revision!==revision){
                revision=v.revision;snapshot={...v,fallbackFiles:snapshot.fallbackFiles}
                for(const f of listeners)f()
              }
              if(fallbackVersion!==v.filesVersion){
                const rows=await rpc('deliveryFiles',{},signal)
                if(signal.aborted)return
                fallbackVersion=v.filesVersion
                snapshot={...snapshot,fallbackFiles:rows.filter(file=>file.seq===-1)}
                for(const f of listeners)f()
              }
            }catch{if(!signal.aborted)await new Promise(done=>setTimeout(done,1500))}
          }
        }
        const entry={read:()=>snapshot,subscribe:fn=>{
          listeners.add(fn)
          if(!life){entries.set(id,entry);life=new AbortController();watch(life.signal)}
          return ()=>{
            listeners.delete(fn)
            if(!listeners.size){life.abort();life=null;entries.delete(id)}
          }
        }}
        entries.set(id,entry)
        return entry
      }
    }
    function DeskBird({phase,sessionId}){
      const canvas=useRef(null)
      React.useLayoutEffect(()=>{
        const el=canvas.current,from=departing
        if(!from||performance.now()-from.time>800||(from.sessionId&&from.sessionId!==sessionId))return
        departing=null
        if(reduced.matches)return
        const r=el.getBoundingClientRect()
        const dx=from.x-r.x-r.width/2,dy=from.y-r.y-r.height/2
        const flight=el.animate([{transform:'translate('+dx+'px,'+dy+'px) scale('+bound(from.size/r.width,1,4)+')'},
          {transform:'none'}],{duration:420,easing:'cubic-bezier(.22,.68,.18,1)'})
        return ()=>flight.cancel()
      },[sessionId])
      useEffect(()=>{
        const g=canvas.current.getContext('2d')
        const loop=animationClock(now=>{
          const t=reduced.matches?0:now/1000,beat=Math.sin(t*(phase==='speaking'?12:4))
          const working=phase==='executing',talk=phase==='speaking'
          const flap=working?[0,1,2,1][Math.floor(t*7)%4]:0
          const look=phase==='thinking'?'wide':working?'effort':talk?'happy':t%4>3.8?'blink':'calm'
          g.clearRect(0,0,64,50);g.imageSmoothingEnabled=false;g.save()
          g.translate(32,29+(working?-Math.abs(beat)*3:beat*.6))
          g.rotate(phase==='thinking'?-.10+.025*beat:working?-.08:0)
          g.drawImage(birdFrame(look,flap,false).art,-pivot.x,-pivot.y)
          if(talk&&beat>=0){g.fillStyle=birdInk.i;g.fillRect(14-pivot.x,24-pivot.y,4,2)}
          g.restore()
          if(phase==='thinking'){g.fillStyle=birdInk.gold;for(let i=0;i<=Math.floor(t*3)%3;i++)g.fillRect(47+i*4,9-i,2,2)}
        })
        return loop.dispose
      },[phase])
      const label=({idle:'待机',thinking:'思考中',executing:'执行中',speaking:'回复中'})[phase]
      return h('canvas',{ref:canvas,width:64,height:50,role:'img','aria-label':'译禾小鸟 · '+label,title:label})
    }
    function Dock({sessionId,views}){
      const source=views(sessionId)
      const snapshot=React.useSyncExternalStore(source.subscribe,source.read)
      const phase=snapshot.phase==='idle'&&snapshot.tasks.length?'executing':snapshot.phase
      return h('div',{className:'yh-task-dock'},h(DeskBird,{sessionId,phase}),snapshot.tasks.length>0&&h('div',{className:'yh-task-lines'},...snapshot.tasks.map(row=>
        h('div',{key:row.id,className:'yh-task-line'},h('span',{title:row.title},row.stage),
          row.total>0&&h('span',null,row.done+' / '+row.total),
          h('progress',{'aria-label':row.stage,max:row.total||1,...(row.total>0&&{value:row.done})})))))
    }
    function GeneralDock({sessionId,ctx,views}){
      const list=ctx.sessions.list
      const blank=React.useSyncExternalStore(fn=>list.subscribe(fn),()=>list.getSnapshot().byId[sessionId]?.blank!==false)
      return blank?null:h(Dock,{views,sessionId,key:sessionId})
    }
    // Background exports can arrive after DSH has finished rendering the turn.
    // Subscribe the original file card to delivery receipts, keeping its preview and action menu.
    function liveDeliveryCards(ctx,views){
      const slot='conversation.chat.turnTail',wrapped=new Map()
      function attach(){
        for(const entry of ctx.slots.entries(slot)){
          if(entry.locale!=='deliverables'||wrapped.has(entry))continue
          const Native=entry.component
          function LiveCards(props){
            const view=views(props.sessionId)
            React.useSyncExternalStore(view.subscribe,()=>view.read().filesVersion)
            return h(Native,{...props})
          }
          wrapped.set(entry,{Native,LiveCards})
          entry.component=LiveCards
        }
      }
      const stop=ctx.slots.subscribe(slot,attach)
      attach()
      return ()=>{
        stop()
        for(const [entry,{Native,LiveCards}] of wrapped)if(entry.component===LiveCards)entry.component=Native
      }
    }
    function FallbackLinks({sessionId,turn,views,openFile}){
      const view=views(sessionId)
      const files=React.useSyncExternalStore(view.subscribe,()=>view.read().fallbackFiles)
      const [error,setError]=React.useState('')
      const visible=files.filter(file=>file.turn===turn.turn)
      if(!visible.length)return null
      async function open(path){
        setError('')
        try{await openFile(path)}catch{setError('暂时无法打开结果文件，请查看项目输出目录。')}
      }
      return h('div',{className:'yh-result-links'},...visible.map(file=>h('button',{
        key:file.path,type:'button',onClick:()=>open(file.path)
      },file.path.split(/[\\/]/).pop())),error&&h('span',{role:'alert'},error))
    }
    function apply(ctx){
      const views=sessionViews(ctx)
      ctx.effect(()=>ctx.slots.registerFactory({name:'yeehe.mascot.dock',scope:'root'},props=>h(Dock,{...props,views})),'会话小鸟')
      ctx.slots.inject('conversation.session.header.actions',()=>ctx.slots.register({name:'conversation.session.header.actions',id:'yeehe-bird',inject:sessionId=>({sessionId,ctx,views})},GeneralDock))
      ctx.effect(()=>liveDeliveryCards(ctx,views),'会话结果文件')
      ctx.slots.inject('conversation.chat.turnTail',()=>ctx.slots.register({
        name:'conversation.chat.turnTail',id:'yeehe-result-fallback',inject:sessionId=>({sessionId,views})
      },FallbackLinks))

      const busy=observeActivity(ctx)
      ctx.on('dispose',()=>busy.dispose())
      ctx.slots.inject('sidebar.brand.mark',()=>ctx.slots.register({name:'sidebar.brand.mark',priority:-10},()=>h(Pet,{busy})))
      ctx.slots.inject('conversation.hero.brand.mark',()=>ctx.slots.register({name:'conversation.hero.brand.mark',priority:-10},()=>h(Flight,{home:true,onPick:question=>fillQuestion(ctx,question)})))
      ctx.effect(()=>ctx.slots.registerFactory({name:'yeehe.mascot.flight',scope:'root'},Flight),'项目小鸟')
      ctx.effect(()=>{
        const css=document.createElement('style')
        css.textContent=`
          .yh-task-dock{flex:none;display:grid;row-gap:3px;justify-items:center;align-content:center;font:inherit;color:var(--dsw-alias-label-secondary,GrayText)}
          .yh-task-dock canvas{display:block;width:70px;height:54px;image-rendering:pixelated;position:relative;z-index:1}
          .yh-task-lines{max-height:76px;max-width:100%;overflow:auto}
          .yh-task-line{width:min(190px,100%);min-width:140px;display:flex;align-items:center;justify-content:center;gap:6px;flex-wrap:wrap;font-size:12px;line-height:1.25;margin:0 0 5px}
          .yh-task-line progress{appearance:none;width:100%;height:4px;border:0;border-radius:3px;overflow:hidden;accent-color:#df5969}
          .yh-task-line progress::-webkit-progress-bar{background:var(--dsw-alias-border-l3,light-dark(#dedada,#4a4a4a))}
          .yh-task-line progress::-webkit-progress-value{background:#df5969;border-radius:3px;transition:width .18s}
          .yh-task-line progress:indeterminate{appearance:auto}
          @media(prefers-reduced-motion:reduce){.yh-task-line progress::-webkit-progress-value{transition:none}}
          .yh-result-links button{display:block;margin-block:6px;background:none;border:0;cursor:pointer;color:var(--dsw-alias-label-link,LinkText);font:inherit;text-decoration:underline;text-align:start;overflow-wrap:anywhere}
          .yh-pet{display:block;width:56px;height:52px;cursor:pointer;-webkit-app-region:no-drag;background:url("${markURL}") center/contain no-repeat}
          .yh-pet[data-ready]{background:none}
          [data-sidebar-toggle] .yh-pet{width:24px;height:24px}
          [data-window-drag]:has(.yh-pet){min-height:64px}
          [data-window-drag] button:not([data-sidebar-toggle]):has(.yh-pet),
          [data-window-drag] [aria-hidden=true]:has(.yh-pet){min-height:52px}
          .yh-flight{position:relative;display:grid;grid-template-rows:auto 32px;justify-items:center;width:min(520px,58vh,100%);margin:0 auto 5px;line-height:1}
          .yh-flight canvas{grid-area:1/1;width:100%;height:auto;display:block;image-rendering:pixelated;pointer-events:none}
          span:has(>div>.yh-flight[data-yh-flight="home"]),span:has(>.yh-flight[data-yh-flight="home"]){flex-basis:100%;width:100%}
          /* The native headline and preview badge share the sibling next to the home mark. */
          span:has(>div>.yh-flight[data-yh-flight="home"])+span,span:has(>.yh-flight[data-yh-flight="home"])+span{display:none}
          .yh-flight-retry{--ink:var(--dsw-alias-label-primary,CanvasText);--surface:var(--dsw-alias-bg-base,Canvas);
            grid-area:2/1;display:inline-flex;align-items:center;justify-content:center;gap:7px;box-sizing:border-box;
            height:32px;padding:0 12px;appearance:none;cursor:pointer;border:1px solid color-mix(in srgb,var(--ink) 43%,var(--surface));
            border-radius:8px;background:color-mix(in srgb,var(--ink) 7%,var(--surface));color:var(--ink);font-family:inherit;font-size:13px;font-weight:500;line-height:1.2;white-space:nowrap}
          .yh-flight-retry:hover:enabled{background:color-mix(in srgb,var(--ink) 12%,var(--surface))}
          .yh-flight-retry:active:enabled{background:color-mix(in srgb,var(--ink) 19%,var(--surface))}
          .yh-flight-retry:focus-visible{outline:2px solid var(--ink);outline-offset:3px}
          .yh-flight-retry:disabled{cursor:default;opacity:.45}
          .yh-flight-retry[hidden]{display:none}
          span:has(>div>.yh-flight[data-yh-flight=home]),span:has(>.yh-flight[data-yh-flight=home]){container-type:inline-size}
          span:has(>div>.yh-flight[data-yh-flight=home])>div{width:100%}
          .yh-flight[data-yh-flight=home]{--ink:var(--dsw-alias-label-primary,CanvasText);--surface:var(--dsw-alias-bg-base,Canvas);--line:color-mix(in srgb,var(--ink) 20%,var(--surface));
            width:min(570px,100%);grid-template-columns:100%;grid-template-rows:clamp(176px,25vh,220px) 32px;align-items:end}
          .yh-flight[data-yh-flight=home] canvas{width:min(354px,58%);align-self:end}
          .yh-guide{grid-area:1/1;align-self:stretch;justify-self:stretch;position:relative;pointer-events:none;font-family:inherit;font-size:13px;font-weight:500;line-height:1.25}
          .yh-guide-bank{position:absolute;top:50%;display:flex;flex-direction:column;gap:6px;transform:translateY(-50%)}
          .yh-guide-bank.left{right:calc(50% + 82px);align-items:flex-end;--from:12px}
          .yh-guide-bank.right{left:calc(50% + 82px);align-items:flex-start;--from:-12px}
          .yh-guide-bank.left .yh-guide-item:nth-child(2),.yh-guide-bank.left .yh-guide-item:nth-child(3){margin-right:15px}
          .yh-guide-bank.right .yh-guide-item:nth-child(2),.yh-guide-bank.right .yh-guide-item:nth-child(4){margin-left:12px}
          .yh-guide-bank.right .yh-guide-item:nth-child(3){margin-left:21px}
          .yh-guide-item,.yh-guide-title{position:relative;display:block;opacity:0;visibility:hidden}
          .yh-topic,.yh-guide-title{box-sizing:border-box;white-space:nowrap;border:1px solid var(--line);color:var(--ink);background:color-mix(in srgb,var(--ink) 4%,var(--surface));border-radius:13px;padding:5px 12px;font:inherit;line-height:18px}
          .left .yh-topic{border-bottom-right-radius:4px}.right .yh-topic{border-bottom-left-radius:4px}
          .yh-topic{display:block;cursor:pointer;appearance:none}
          .yh-topic:hover,.yh-topic:focus-visible{border-color:color-mix(in srgb,#df7379 70%,var(--ink));background:color-mix(in srgb,#df7379 12%,var(--surface))}
          .yh-topic:focus-visible{outline:2px solid var(--ink);outline-offset:2px}
          .yh-guide-title{position:absolute;left:50%;top:calc(100% - min(354px,58cqw) * .35 - 35px);translate:-50% 0;background:var(--surface);font-weight:600;border-radius:13px 13px 13px 4px}
          .yh-guide-title::after{content:'';position:absolute;bottom:-4px;left:30%;width:6px;height:6px;background:var(--surface);border:solid var(--line);border-width:0 1px 1px 0;transform:rotate(45deg)}
          [data-guide=shown] .yh-guide-title,[data-guide=shown] .yh-guide-item{opacity:1;visibility:visible;animation:yh-appear .32s cubic-bezier(.22,.9,.3,1.15) var(--delay,0s) backwards}
          [data-guide=shown] .yh-topic{pointer-events:auto}
          [data-guide=burst] .yh-guide-title,[data-guide=burst] .yh-guide-item{visibility:visible;animation:yh-pop .24s ease-out both}
          [data-guide=burst] .yh-guide-item::after{content:'';position:absolute;left:50%;top:50%;width:3px;height:3px;color:#e59884;animation:yh-sparks .27s ease-out both}
          @keyframes yh-appear{from{opacity:0;transform:translate(var(--from,0px),7px) scale(.85)}to{opacity:1;transform:none}}
          @keyframes yh-pop{0%{opacity:1;transform:scale(1)}35%{opacity:.95;transform:scale(1.09)}100%{opacity:0;transform:scale(.9)}}
          @keyframes yh-sparks{from{box-shadow:-12px -5px,13px -5px,-13px 6px,12px 7px}to{box-shadow:-39px -19px,42px -16px,-36px 18px,38px 19px}}
          @container (max-width:435px){
            .yh-flight[data-yh-flight=home]{grid-template-rows:126px auto 32px;row-gap:6px}
            .yh-flight[data-yh-flight=home] canvas{width:242px;max-width:95%}
            .yh-flight[data-yh-flight=home] .yh-flight-retry{grid-area:3/1}
            .yh-guide{position:static;grid-area:2/1;display:flex;justify-content:center;align-content:start;flex-wrap:wrap;gap:4px}
            .yh-guide-title{top:0}.yh-guide-bank{display:contents}
            .yh-guide .yh-guide-bank .yh-guide-item:nth-child(n){margin:0}
            .yh-topic{padding:3px 7px;font-size:12px}
          }
          @media(prefers-reduced-motion:reduce){.yh-guide *,.yh-guide *::after{animation:none!important}}
          .yh-flight-overlay{position:fixed;inset:0;width:100vw;height:100vh;image-rendering:pixelated;pointer-events:none;z-index:999}
          .yh-flight-dialog{position:fixed;inset:0;padding:0;margin:0;border:0;width:100vw;height:100vh;max-width:none;max-height:none;background:transparent;overflow:hidden}
          .yh-flight-dialog::backdrop{background:transparent}
          .yh-flight-dialog button{position:absolute;right:20px;top:var(--dsh-frame-overlay-top,calc(var(--dsh-windows-titlebar-height,0px) + 18px));z-index:1000;-webkit-app-region:no-drag;cursor:pointer;padding:7px 13px;border-radius:8px;border:1px solid #ffffff45;background:#292839dd;color:white;font:inherit}
          /* The pinned host has no slot for the running turn's decorative icon. Retain its native status and clock. */
          [data-chat-running] span[aria-hidden=true]:has(>span+svg){background:url("${markURL}") center/contain no-repeat;image-rendering:pixelated}
          [data-chat-running] span[aria-hidden=true]:has(>span+svg)>*{visibility:hidden}
          @media(max-height:500px){.yh-flight{width:min(220px,42vh,100%)}}
          @media(prefers-reduced-motion:reduce){.yh-flight{grid-template-rows:auto}.yh-flight-retry{display:none}}
        `
        const favicon=document.createElement('link')
        favicon.rel='icon';favicon.type='image/png';favicon.href=markURL
        document.head.append(css,favicon)
        return ()=>{css.remove();favicon.remove()}
      },'小鸟外观')
    }
    return {inject:['slots','sessions','connection','conversation','uiWorkspace'],apply}
  },
})
