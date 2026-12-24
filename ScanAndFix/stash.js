/* Stash, alive: Unbrick's squirrel as a puppet for the app's page.
 *
 *   Stash.mount(element)   puts him in the element and starts him. Resolves true if he is showing, false if he can't be.
 *                          Calling it again moves him to the new element. He stands on its bottom edge and keeps his shape.
 *   Stash.mood(name)       "idle", "working", "happy", "worried" or "wave" (one wave, then idle). Unknown names mean idle.
 *   Stash.unmount()        takes him away.
 *
 * He is the picture in brand/stash-portrait.png taken apart by pet/puppet/make_layers.py (stash/colour.jpg and alpha.png):
 * every piece hangs on the one behind it, so nothing can come loose. Nothing here is a loop: blinks, glances, breathing and
 * ear flicks each run on their own uneven clock, and head, ears, curl, tail, arm and paper are springs that follow late.
 * 30 pictures a second, none while he can't be seen, one still picture for people who ask for less movement, and a plain
 * picture where the computer can't draw him.
 */
(function () {
"use strict";
if (window.Stash) return;
var here = document.currentScript && document.currentScript.src || location.href;
function file(name) { var u = new URL("stash/" + name, here), t = new URL(here).searchParams.get("t") || new URLSearchParams(location.search).get("t"); if (t) u.searchParams.set("t", t); return u.href; }

// ---------------- where each piece sits: [x, y, width, height on the sheet, x, y in the portrait] ----------------
var MAP = {head: [0,0,740,718,190,-46], body: [744,0,610,479,196,545], paper: [1358,0,304,344,280,680], tail: [1666,0,372,410,394,-80], tail2: [1666,414,120,312,680,452], arm: [30,728,144,290,578,664], curl: [400,760,114,110,418,46], paw: [230,760,108,108,0,0], lid0: [744,484,166,196,248,248], white0: [914,484,166,196,248,248], dark0: [1084,484,166,196,248,248], glint0: [1254,484,166,196,248,248], lid1: [744,690,154,176,476,258], white1: [902,690,154,176,476,258], dark1: [1060,690,154,176,476,258], glint1: [1218,690,154,176,476,258]};
var SHEET = [2048, 1024], VIEW = [44, -96, 964, 1100];                 // the part of the portrait's space the canvas shows
var MOODS = ["idle", "working", "happy", "worried", "wave"];

// ---------------- drawing ----------------
var COMMON = [
"precision highp float;",
"uniform vec4 uB;",        // breath, sway, stretch, -
"uniform vec4 uH;",        // yaw, pitch, roll, up-down
"uniform vec4 uF;",        // left ear, right ear, smile, jaw
"uniform vec4 uW;",        // brow left, brow right, blink, nose
"uniform float uT; uniform vec4 uV;",
"vec2 turn(vec2 p, vec2 c, float a){ float s=sin(a), k=cos(a); p-=c; return c+vec2(p.x*k-p.y*s, p.x*s+p.y*k); }",
"float bump(vec2 p, vec2 c, vec2 r){ vec2 d=(p-c)/r; return exp(-dot(d,d)); }",
"vec2 body(vec2 p){",
"  float h=clamp((1024.-p.y)/420.,0.,1.35), g=(p.y-810.)/150.; g=exp(-g*g);",
"  p.x+=(p.x-505.)*.022*uB.x*g; p.y-=8.*uB.x*smoothstep(1000.,700.,p.y);",
"  p.x+=uB.y*h*(.35+.65*h);",
"  return vec2(505.+(p.x-505.)*(1.-.5*uB.z), 1024.+(p.y-1024.)*(1.+uB.z)); }",
"float depth(vec2 p){",     // how far each part of the head stands out towards us
"  vec2 a=(p-vec2(498.,385.))/vec2(300.,p.y<385.?247.:272.); float d=1.-dot(a,a), z=d>0.?225.*d*(1.35-.35*d):max(110.*d,-40.);",
"  vec2 m=(p-vec2(440.,488.))/vec2(188.,138.); d=1.-dot(m,m); if(d>0.) z+=70.*d*(1.5-.5*d);",
"  vec2 n=(p-vec2(415.,441.))/vec2(50.,38.); d=1.-dot(n,n); if(d>0.) z+=34.*d; return z; }",
"vec2 face(vec2 p){",       // expression: everything the skin itself does
"  float s=uF.z, j=uF.w; vec2 q=p;",
"  q+=bump(p,vec2(322.,500.),vec2(46.,40.))*vec2(-5.,-11.)*s + bump(p,vec2(500.,486.),vec2(50.,42.))*vec2(5.,-11.)*s;",   // cheeks
"  q.y+=bump(p,vec2(400.,590.),vec2(110.,60.))*11.*j;",                                                                     // chin
"  q.y-=bump(p,vec2(322.,238.),vec2(84.,44.))*uW.x + bump(p,vec2(560.,248.),vec2(80.,44.))*uW.y;",                          // brows
"  float e0=bump(p,vec2(331.,350.),vec2(96.,104.)), e1=bump(p,vec2(552.,350.),vec2(88.,96.));",
"  q.y+=(372.-p.y)*uW.z*(e0+e1);",                                                                                          // eyes squeeze a little as they shut
"  q+=bump(p,vec2(413.,444.),vec2(56.,40.))*vec2(uW.w*.5,uW.w);",                                                           // nose
"  if(p.y<330.){ vec2 a=(p-vec2(498.,385.))/vec2(300.,247.); float w=smoothstep(.02,.40,length(a)-1.);",                    // ears bend from their roots
"    if(p.x<446.) q=turn(q,vec2(332.,178.),uF.x*w); else if(p.x>600.) q=turn(q,vec2(728.,218.),uF.y*w); }",
"  return q; }",
"vec2 headAt(vec2 p, float z){",
"  vec3 v=vec3(p-vec2(500.,604.),z+46.); float s=sin(uH.x), c=cos(uH.x), z0=v.z;",
"  v=vec3(v.x*c+v.z*s, v.y, v.z*c-v.x*s); s=sin(uH.y); c=cos(uH.y); v=vec3(v.x, v.y*c+v.z*s, v.z*c-v.y*s);",
"  vec2 r=v.xy*(2600.-z0)/(2600.-v.z); r=turn(r,vec2(0.),uH.z)+vec2(500.,604.);",
"  vec2 n=body(vec2(500.,640.))-vec2(500.,640.); return r+n+vec2(0.,uH.w); }",
"vec2 head(vec2 p){ return headAt(face(p),depth(p)); }",
"vec4 clip(vec2 p){ return vec4((p.x-uV.x)/uV.z*2.-1., 1.-(p.y-uV.y)/uV.w*2., 0., 1.); }"].join("\n");

var GRID = "attribute vec2 aP; uniform vec4 uR, uA; varying vec2 vS, vT; void main(){ vec2 p=uR.xy+aP*uR.zw; vS=p; vT=uA.xy+aP*uA.zw; ";
var SPRITE = "varying vec2 vT; uniform sampler2D uC, uM; uniform vec4 uI; void main(){ float a=texture2D(uM,vT,uI.z).r*uI.x; gl_FragColor=vec4(texture2D(uC,vT).rgb*a*uI.y, a); }";
var PROGRAMS = {
  // tail, body, paper, paws, arm and their soft shadows. uK picks the piece, uP moves it
  part: [GRID + [
    "if(uK<.5){ float h=clamp((420.-p.y)/330.,-.4,1.3); p=turn(p,vec2(590.,520.),uP.x*h*.5); p=turn(p,vec2(580.,190.),uP.y*smoothstep(260.,-40.,p.y)); vec2 n=body(vec2(590.,620.))-vec2(590.,620.); p+=n; }",
    "else if(uK<1.5) p=body(p);",
    "else if(uK<2.5){ vec2 n=body(vec2(430.,850.))-vec2(430.,850.); p=turn(p,vec2(300.,900.),uP.z)+uP.xy+n; }",
    "else if(uK>4.5) p=uP.xy+turn(p-vec2(54.),vec2(0.),uQ.x)*uQ.y+body(vec2(430.,850.))-vec2(430.,850.);",
    "else { vec2 S=vec2(650.,730.), E=vec2(650.,822.);",
    "  if(uK>3.5) p=uP.zw+turn(p-vec2(54.),vec2(0.),uQ.x)*uQ.y;",
    "  float w=uK>3.5?1.:smoothstep(770.,872.,p.y); p=turn(p,E,uP.y*w); p=turn(p,S,uP.x); p+=body(S)-S+vec2(0.,uQ.z); }",
    "gl_Position=clip(p+uO); }"].join("\n"), SPRITE, "uniform float uK; uniform vec4 uP, uQ; uniform vec2 uO; "],
  head: [GRID + "gl_Position=clip(head(p)); }", SPRITE, ""],
  // the curl on his head: soft at the root, whippy at the tip
  curl: [GRID + "float w=.55*smoothstep(150.,52.,p.y)+.6*smoothstep(492.,436.,p.x)*smoothstep(40.,95.,p.y); vec2 q=turn(p,vec2(506.,150.),uP.x*w); gl_Position=clip(headAt(q,8.)); }", SPRITE, "uniform vec4 uP; "],
  eye: [GRID + "gl_Position=clip(head(p)); }", [
    "varying vec2 vS, vT; uniform sampler2D uC, uM; uniform vec4 uA, uR, uD, uG2, uL, uRing, uIris; uniform vec2 uG, uX; uniform float uZ;",
    "vec2 at(vec2 p, vec2 o){ vec2 t=clamp((p-uR.xy)/uR.zw,vec2(.012),vec2(.988)); return o+t*uA.zw; }",
    "float away(vec2 p, vec4 e, float t){ float c=cos(t), s=sin(t); p-=e.xy; p=vec2(p.x*c+p.y*s,-p.x*s+p.y*c)/e.zw; float r=length(p)+1e-5; return (r-1.)*r/(length(p/e.zw)+1e-5); }",
    "void main(){ vec2 p=vS; float back=texture2D(uM,at(p,uD.zw)).r;",
    "  vec3 col=texture2D(uC,at(p,uD.zw)).rgb;",
    "  vec4 I=vec4(uIris.xy+uG,uIris.zw*uG2.x); float d=away(p,I,uX.x), m=clamp(.5-d/(1.6*uZ),0.,1.);",
    "  col*=1.-.16*smoothstep(9.,0.,d);",
    "  vec2 q=(p-I.xy)/uG2.x+uIris.xy; vec3 k=texture2D(uC,at(q,uG2.zw)).rgb; vec2 r=p-uG*.45;",
    "  k+=vec3(.51,.50,.485)*texture2D(uM,at(r,uG2.zw)).r*smoothstep(1.,-6.,d); k*=.86+.14*smoothstep(0.,-7.,d); col=mix(col,k,m);",
    "  r=p-uG*.86; float g=texture2D(uM,at(r,uL.zw)).r; col=mix(col,texture2D(uC,at(r,uL.zw)).rgb,g);",
    // lids: two curved edges that meet. uLid = upper, lower, happy, slant
    "  vec2 n=(p-uRing.xy)/uRing.zw; float b=1.-min(n.x*n.x,1.3), up=uLid.x, lo=uLid.y;",
    "  float meet=mix(-.02+.27*b,.20-.44*b,uLid.z);",
    "  float W=mix(1.12,meet,lo), U=mix(-.02-1.08*sqrt(max(b,0.)),W,up)+uLid.w*n.x*(1.-up); U=min(U,W);",
    "  float pu=(n.y-U)*uRing.w, pl=(n.y-W)*uRing.w;",
    "  col*=1.-(.08+.42*smoothstep(.04,.35,up))*(1.-smoothstep(-2.,mix(12.,28.,up),pu)); col*=1.-.22*smoothstep(-12.,0.,pl);",
    "  float cu=clamp(.5-pu/(1.5*uZ),0.,1.), cl=clamp(.5+pl/(1.5*uZ),0.,1.);",
    "  vec2 f=p; f.y=uRing.y+.5*uRing.w+pu; float top=uR.y+4.; if(f.y<top) f.y=2.*top-f.y; vec3 lid=texture2D(uC,at(f,uA.xy)).rgb;",
    "  lid*=(.93+.09*smoothstep(1.05,.3,length(n)))*(1.-.20*smoothstep(-16.,0.,pu)*up);",
    "  f=p; f.y=uRing.y+.5*uRing.w+pl; if(f.y>uR.y+uR.w-4.) f.y=2.*(uR.y+uR.w-4.)-f.y; vec3 low=texture2D(uC,at(f,uA.xy)).rgb*(1.03-.14*smoothstep(14.,0.,pl));",
    "  col=mix(col,low,cl); col=mix(col,lid,cu);",
    "  float shut=smoothstep(.10,.75,up), taper=smoothstep(1.02,.80,abs(n.x)), half_=mix(1.1,2.5,shut)*max(1.,uZ*.75);",
    "  float lash=clamp((half_-abs(pu+half_*.4))/(1.4*uZ)+.5,0.,1.)*taper*smoothstep(.03,.18,up+abs(uLid.w)*.3); col=mix(col,vec3(.24,.135,.105),lash*.92);",
    "  gl_FragColor=vec4(col,1.)*back; }"].join("\n"), "", "uniform vec4 uLid; "],
  mouth: [GRID + "gl_Position=clip(head(p)); }", [
    "varying vec2 vS; uniform vec2 uU[4], uLw[4]; uniform vec4 uJ, uN; uniform float uZ;",      // uJ: tongue x, y, size, open; uN: line under the nose
    "vec2 cub(vec2 a, vec2 b, vec2 c, vec2 d, float t){ float s=1.-t; return s*s*s*a+3.*s*s*t*b+3.*s*t*t*c+t*t*t*d; }",
    "vec3 cord(vec2 g, float r){ vec2 n=g/r; float h=sqrt(max(0.,1.-dot(n,n))); float l=dot(vec3(n,h),vec3(-.36,-.50,.79)); return mix(vec3(.34,.19,.17),vec3(.70,.49,.455),clamp(l,0.,1.))+.16*pow(clamp(l,0.,1.),7.); }",
    "void main(){ vec2 p=vS; vec4 o=vec4(0.); float bu=1e9, bl=1e9, yu=-1e4, yl=-1e4; vec2 gu=vec2(0.), gl=vec2(0.), a=uU[0], c=uLw[0], b, d;",
    "  for(int i=1;i<=16;i++){ float t=float(i)/16.; b=cub(uU[0],uU[1],uU[2],uU[3],t); d=cub(uLw[0],uLw[1],uLw[2],uLw[3],t);",
    "    vec2 e=b-a; float k=clamp(dot(p-a,e)/dot(e,e),0.,1.); vec2 g=p-a-e*k; float q=dot(g,g); if(q<bu){bu=q;gu=g;} if(p.x>=a.x&&p.x<b.x) yu=mix(a.y,b.y,(p.x-a.x)/(b.x-a.x));",
    "    e=d-c; k=clamp(dot(p-c,e)/dot(e,e),0.,1.); g=p-c-e*k; q=dot(g,g); if(q<bl){bl=q;gl=g;} if(p.x>=c.x&&p.x<d.x) yl=mix(c.y,d.y,(p.x-c.x)/(d.x-c.x)); a=b; c=d; }",
    "  bu=sqrt(bu); bl=sqrt(bl); float R=5.3, aa=1.5*uZ, open=uJ.w;",
    "  float sh=smoothstep(15.,2.,min(length(gu-vec2(0.,4.)),length(gl-vec2(0.,4.))))*.20; o=vec4(.33*sh,.24*sh,.19*sh,sh);",
    "  float in_=(yu>-9e3&&yl>-9e3)?clamp((p.y-yu)/aa+.5,0.,1.)*clamp((yl-p.y)/aa+.5,0.,1.)*smoothstep(0.,.06,open):0.;",
    "  vec3 deep=mix(vec3(.27,.10,.11),vec3(.45,.17,.18),clamp((p.y-yu)/60.,0.,1.));",
    "  vec2 t=(p-uJ.xy)/(vec2(23.,18.)*uJ.z); float td=(length(t)-1.)*18.*uJ.z, ta=clamp(.5-td/aa,0.,1.);",
    "  vec3 tc=mix(vec3(.955,.845,.855),vec3(.80,.60,.635),clamp(.45+.42*t.y+.12*t.x+.12*dot(t,t),0.,1.)); tc=mix(tc,vec3(.86,.50,.53),smoothstep(.05,.4,open)*.75);",
    "  float kt=mix(ta,ta*in_,smoothstep(.02,.14,open)); o=mix(o,vec4(deep,1.),in_); o=mix(o,vec4(tc,1.),kt);",
    "  float al=clamp((R-bl)/aa+.5,0.,1.)*smoothstep(0.,.05,open); o=mix(o,vec4(cord(gl,R)*.97,1.),al);",
    "  float au=clamp((R-bu)/aa+.5,0.,1.); float poke=ta*step(p.x,uJ.x+12.)*(1.-smoothstep(.02,.14,open)); au*=1.-poke; o=mix(o,vec4(cord(gu,R),1.),au);",
    "  vec2 e=uN.zw-uN.xy; float k=clamp(dot(p-uN.xy,e)/dot(e,e),0.,1.); vec2 g=p-uN.xy-e*k; o=mix(o,vec4(cord(g,4.6),1.),clamp((4.6-length(g))/aa+.5,0.,1.));",
    "  gl_FragColor=o; }"].join("\n"), ""],
  whisker: ["attribute vec3 aW; uniform vec4 uS[6]; uniform vec2 uY[6]; varying vec2 vE; void main(){ int i=int(aW.x+.5); vec4 s=vec4(0.); vec2 y=vec2(0.); for(int k=0;k<6;k++) if(k==i){ s=uS[k]; y=uY[k]; }" +
    "float t=aW.y; vec2 b=s.xy, d=s.zw-b; vec2 p=b+turn(d*t,vec2(0.),y.x*t+y.y*t*t); vec2 q=b+turn(d*(t+.02),vec2(0.),y.x*(t+.02)+y.y*(t+.02)*(t+.02)); vec2 n=normalize(q-p); n=vec2(-n.y,n.x);" +
    "float w=(2.6-1.4*t)+uZ; vE=vec2(aW.z*w,2.6-1.4*t); float z=mix(depth(b)+6.,60.,t); vec2 f=face(b)-b; gl_Position=clip(headAt(p+f+n*aW.z*w,z)); }",
    "varying vec2 vE; void main(){ float a=clamp((vE.y-abs(vE.x))/(1.1*uZ)+.5,0.,1.); float l=1.-abs(vE.x+vE.y*.35)/(vE.y*1.5); gl_FragColor=vec4(mix(vec3(.40,.36,.34),vec3(.74,.71,.685),clamp(l,0.,1.))*a,a); }", "uniform float uZ; ", "uniform float uZ; "]
};
var WHISKERS = [[335,463,110,382],[335,479,110,430.5],[335,494.5,110,484],[503,464.5,780,381.5],[503,480,780,433],[503,496.5,780,490.5]];
var EYES = [{ring: [331.1,346.5,79.1,93.7], iris: [327,347.9,62.9,83.1], tilt: 0}, {ring: [552.7,346,72.3,83.8], iris: [546.9,348.1,55.6,73.3], tilt: .042}];

function Painter(canvas, soft) {
  var o = {alpha: true, premultipliedAlpha: true, antialias: false, depth: false, stencil: false, powerPreference: "low-power", failIfMajorPerformanceCaveat: !soft};
  var gl = canvas.getContext("webgl", o) || canvas.getContext("experimental-webgl", o); if (!gl) return null;
  var prog = {}, name;
  function shader(type, src) { var s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS) && !gl.isContextLost()) throw new Error(gl.getShaderInfoLog(s)); return s; }
  for (name in PROGRAMS) {
    var d = PROGRAMS[name], p = gl.createProgram(), u = {};
    gl.attachShader(p, shader(gl.VERTEX_SHADER, COMMON + "\n" + (d[2] || "") + d[0])); gl.attachShader(p, shader(gl.FRAGMENT_SHADER, "precision highp float;\n" + (d[3] || "") + d[1]));
    gl.bindAttribLocation(p, 0, name === "whisker" ? "aW" : "aP"); gl.linkProgram(p); if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p) || "link");
    for (var i = 0, n = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i < n; i++) { var k = gl.getActiveUniform(p, i).name.replace("[0]", ""); u[k] = gl.getUniformLocation(p, k); }
    prog[name] = {p: p, u: u};
  }
  function grid(n) {
    var v = [], ix = [], x, y; for (y = 0; y <= n; y++) for (x = 0; x <= n; x++) v.push(x / n, y / n);
    for (y = 0; y < n; y++) for (x = 0; x < n; x++) { var a = y * (n + 1) + x; ix.push(a, a + 1, a + n + 1, a + 1, a + n + 2, a + n + 1); }
    var b = gl.createBuffer(), e = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(v), gl.STATIC_DRAW);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, e); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(ix), gl.STATIC_DRAW); return {b: b, e: e, n: ix.length};
  }
  var fine = grid(38), rough = grid(10), wv = [], wb = gl.createBuffer(), i2, j;
  for (i2 = 0; i2 < 6; i2++) for (j = 0; j < 12; j++) { var t0 = j / 12, t1 = (j + 1) / 12; wv.push(i2, t0, -1, i2, t1, -1, i2, t0, 1, i2, t1, -1, i2, t1, 1, i2, t0, 1); }
  gl.bindBuffer(gl.ARRAY_BUFFER, wb); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(wv), gl.STATIC_DRAW); gl.enableVertexAttribArray(0);
  function texture(unit, img, fmt) {
    var t = gl.createTexture(); gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, t); gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE);
    gl.texImage2D(gl.TEXTURE_2D, 0, fmt, fmt, gl.UNSIGNED_BYTE, img); gl.generateMipmap(gl.TEXTURE_2D);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    var x = !soft && gl.getExtension("EXT_texture_filter_anisotropic"); if (x) gl.texParameterf(gl.TEXTURE_2D, x.TEXTURE_MAX_ANISOTROPY_EXT, 4);
  }
  var cur, S;
  function use(n) { cur = prog[n]; gl.useProgram(cur.p); var u = cur.u; gl.uniform4fv(u.uB, S.B); gl.uniform4fv(u.uH, S.H); gl.uniform4fv(u.uF, S.F); gl.uniform4fv(u.uW, S.W); gl.uniform4fv(u.uV, VIEW); if (u.uC) gl.uniform1i(u.uC, 0); if (u.uM) gl.uniform1i(u.uM, 1); if (u.uZ) gl.uniform1f(u.uZ, S.px); }
  function sheet(n) { var m = MAP[n]; return [m[0] / SHEET[0], m[1] / SHEET[1], m[2] / SHEET[0], m[3] / SHEET[1]]; }
  function mesh(g) { gl.bindBuffer(gl.ARRAY_BUFFER, g.b); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0); gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, g.e); gl.drawElements(gl.TRIANGLES, g.n, gl.UNSIGNED_SHORT, 0); }
  function piece(n, g) { var m = MAP[n]; gl.uniform4f(cur.u.uR, m[4], m[5], m[2], m[3]); gl.uniform4fv(cur.u.uA, sheet(n)); mesh(g); }
  function part(n, k, P, Q, shadow) {
    var u = cur.u; gl.uniform1f(u.uK, k); gl.uniform4fv(u.uP, P || [0, 0, 0, 0]); gl.uniform4fv(u.uQ, Q || [0, 0, 0, 0]);
    if (shadow) { gl.blendFuncSeparate(gl.ZERO, gl.ONE_MINUS_SRC_ALPHA, gl.ZERO, gl.ONE); gl.uniform4f(u.uI, shadow[2], 0, shadow[3], 0); gl.uniform2f(u.uO, shadow[0], shadow[1]); piece(n, rough); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA); }
    gl.uniform4f(u.uI, 1, 1, -.4, 0); gl.uniform2f(u.uO, 0, 0); piece(n, rough);
  }
  var who = gl.getExtension("WEBGL_debug_renderer_info"), by = who && gl.getParameter(who.UNMASKED_RENDERER_WEBGL) || "";
  return {
    gl: gl, byHand: soft || /swiftshader|llvmpipe|softpipe|software|basic render/i.test(by),
    load: function (c, a) { texture(0, c, gl.RGB); texture(1, a, gl.LUMINANCE); },
    draw: function (s) {
      S = s; gl.viewport(0, 0, canvas.width, canvas.height); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT); gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA); gl.disable(gl.DEPTH_TEST);
      var arm = [s.arm[0], s.arm[1], s.paw[0], s.paw[1]], pawQ = [s.paw[2], s.paw[3], s.shoulder, 0], armQ = [0, 0, s.shoulder, 0], out = s.arm[0] < -.62, u;
      function drawArm() { part("arm", 3, arm, armQ, out ? [6, 16, .30, 3.2] : [5, 9, .22, 3]); part("paw", 4, arm, pawQ, [2, 6, .24, 3]); }
      use("part"); part("tail2", 0, s.tail); part("tail", 0, s.tail); part("body", 1);
      if (!out) drawArm();
      part("paper", 2, s.paper, null, [7, 9, .26, 3.4]);
      // the paw that holds the paper goes wherever the paper goes
      gl.uniform2f(cur.u.uO, 0, 0); hold(s);
      use("curl"); gl.uniform4fv(cur.u.uP, [s.curl, 0, 0, 0]); gl.uniform4f(cur.u.uI, 1, 1, -.4, 0); piece("curl", rough);
      use("eye"); u = cur.u;
      for (var i = 0; i < 2; i++) {
        var e = EYES[i], w = sheet("white" + i), k = sheet("dark" + i), g = sheet("glint" + i);
        gl.uniform4f(u.uD, 0, 0, w[0], w[1]); gl.uniform4f(u.uG2, s.iris, 0, k[0], k[1]); gl.uniform4f(u.uL, 0, 0, g[0], g[1]); gl.uniform4fv(u.uRing, e.ring); gl.uniform4fv(u.uIris, e.iris);
        gl.uniform2f(u.uG, s.gaze[0] + (i ? -1 : 1) * s.gaze[2], s.gaze[1]); gl.uniform2f(u.uX, e.tilt, 0); gl.uniform4f(u.uLid, s.lids[i][0], s.lids[i][1], s.lids[2], s.lids[3] * (i ? 1 : -1)); piece("lid" + i, rough);
      }
      use("head"); gl.uniform4f(cur.u.uI, 1, 1, -.4, 0); piece("head", fine);
      use("mouth"); u = cur.u; gl.uniform4f(u.uR, 306, 456, 214, 150); gl.uniform4f(u.uA, 0, 0, 1, 1); gl.uniform2fv(u.uU, s.lipU); gl.uniform2fv(u.uLw, s.lipL); gl.uniform4fv(u.uJ, s.tongue); gl.uniform4fv(u.uN, s.under); mesh(rough);
      use("whisker"); u = cur.u; gl.uniform4fv(u.uS, [].concat.apply([], WHISKERS)); gl.uniform2fv(u.uY, s.whisk); gl.bindBuffer(gl.ARRAY_BUFFER, wb); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0); gl.drawArrays(gl.TRIANGLES, 0, wv.length / 3);
      if (out) { use("part"); drawArm(); }
    }
  };
  function hold(s) {      // the left paw, drawn as its own small piece riding on the paper
    var a = s.paper, c = Math.cos(a[2]), n = Math.sin(a[2]), x = 306 - 300, y = 900 - 900; gl.uniform4f(cur.u.uP, 0, 0, 0, 0);
    part("paw", 5, [a[0] + 300 + x * c - y * n, a[1] + 900 + x * n + y * c, 0, 0], [a[2] * .6 + 2.6, .88, 0, 0], [5, 8, .30, 3]);
  }
}

// ---------------- acting ----------------
function random(seed) { var a = seed >>> 0; return function () { a = a + 0x6D2B79F5 | 0; var t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }
function ease(t, a, b) { t = clamp((t - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); }
function keys(t, k) { if (t <= k[0][0]) return k[0][1]; for (var i = 1; i < k.length; i++) if (t < k[i][0]) return k[i - 1][1] + (k[i][1] - k[i - 1][1]) * ease(t, k[i - 1][0], k[i][0]); return k[k.length - 1][1]; }
function Spring(hz, damp, x) { this.w = 6.2832 * hz; this.d = damp; this.x = x || 0; this.v = 0; }
Spring.prototype.to = function (goal, dt) { this.v += (this.w * this.w * (goal - this.x) - 2 * this.d * this.w * this.v) * dt; this.x += this.v * dt; return this.x; };

//            smile  open  upper lid, lower lid, slant, ears, brows, head down, breaths, tail, mouth width, paper up, eye size
var FEEL = {
  idle:    {smile: .10, open: 0,   up: .02, low: .00, slant: 0,   ear: 0,   brow: 0,  dip: 0,  breath: 1,    tail: 1,   wide: 1,   paper: 0,  iris: .965, tongue: 1},
  working: {smile: -.12, open: 0,  up: .07, low: .06, slant: 0,   ear: 3,   brow: -3, dip: 5,  breath: 1,    tail: .8,  wide: .84, paper: 20, iris: .965, tongue: 1.04},
  happy:   {smile: 1,   open: .30, up: .03, low: .46, slant: 0,   ear: 7,   brow: 5,  dip: -7, breath: 1.25, tail: 2.2, wide: 1.05, paper: 3, iris: 1.0,  tongue: 1},
  worried: {smile: -1,  open: 0,   up: .15, low: .10, slant: .42, ear: -19, brow: 4,  dip: 11, breath: 1.55, tail: .4,  wide: .86, paper: 9,  iris: .93,  tongue: .0}
};
FEEL.wave = Object.assign({}, FEEL.happy, {open: .22, low: .30, tail: 1.6});

function Actor(seed) {
  var rnd = random(seed), R = function (a, b) { return a + (b - a) * rnd(); }, tab = [], i, t = 0, D = Math.PI / 180;
  for (i = 0; i < 1024; i++) tab.push(rnd() * 2 - 1);
  function noise(x, k) { x += k * 97.31; var n = Math.floor(x), f = x - n; f = f * f * f * (f * (6 * f - 15) + 10); return tab[n & 1023] * (1 - f) + tab[n + 1 & 1023] * f; }
  function restless(k) { return .65 * noise(t * .62, k) + .35 * noise(t * 1.35, k + 7); }
  function drift(k, speed) { return .7 * noise(t * speed, k) + .3 * noise(t * speed * 2.7, k + 13); }
  var sp = {yaw: [1.55, .82], pitch: [1.7, .80], roll: [1.15, .72], gx: [9, .95], gy: [9, .95], sway: [.75, .85], stretch: [2.9, .34], dip: [1.5, .7], earL: [2.7, .30], earR: [2.9, .28], curl: [2.3, .16], tail: [.62, .34], tip: [.95, .26],
    px: [1.6, .5], py: [1.5, .55], pr: [1.35, .42], arm: [1.75, .62], fore: [2.3, .50], wrist: [2.8, .36], pawX: [2.2, .9], smile: [2.4, .82], open: [3.0, .72], up: [3.2, .9], low: [3.2, .85], slant: [2.4, .9], brow: [2.6, .6], wide: [2.4, .9], iris: [1.6, .8],
    tongue: [2.6, .8], ear: [1.7, .5], shoulder: [2.2, .7], wh: [2.6, .25], joy: [6, .9]}, s = {};
  for (i in sp) s[i] = new Spring(sp[i][0], sp[i][1]);
  s.wide.x = 1; s.iris.x = .965; s.tongue.x = 1;
  var mood = "idle", since = 0, att = {x: 0, y: 0, k: .6}, tilt = 0, lean = 0, breath = 0, pace = 1, fill = 1, hy = 0;
  var next = {look: R(1.2, 2.4), blink: R(.8, 2), flick: R(2, 5), sniff: R(4, 9), lean: R(3, 6), act: 0}, blinks = [], flick = null, sniffAt = -9, plan = [], act = null, last = {}, mouse = {x: 0, y: 0, t: -99, bored: 0};

  function look(x, y, k) { var far = Math.abs(x - att.x) + Math.abs(y - att.y); att = {x: x, y: y, k: k === undefined ? .6 : k}; if (far > .55 && rnd() < .5 && t - (last.blinked || -9) > 1.6) blink(t + R(0, .05)); }
  function blink(at) { if (!blinks.length || at > blinks[blinks.length - 1].t + .3) { blinks.push({t: at, d: R(.9, 1.15)}); last.blinked = at; next.blink = Math.max(next.blink, at + 2); } }
  function later(d, f) { plan.push({t: t + d, f: f}); }
  function clear() { plan = []; }
  function lid(at) { var v = 0; blinks = blinks.filter(function (b) { return at < b.t + .6; }); blinks.forEach(function (b) { var q = (at - b.t) / b.d; v = Math.max(v, ease(q, 0, .085) * (1 - ease(q, .125, .33))); }); return v; }      // shuts fast, opens slower

  // what he does with his attention, by mood. Each says when to choose again
  var beats = {
    idle: function () {
      var r = rnd(), side = rnd() < .5 ? -1 : 1;
      if (last.away) { last.away = false; look(R(-.06, .06), R(-.05, .08), .5); if (rnd() < .35) tilt = R(-3, 3); return R(1.4, 3.4); }
      last.away = true;
      if (r < .34) { look(side * R(.45, .95), R(-.35, .25), R(.25, .6)); return R(.7, 1.6); }                                                     // something over there
      if (r < .54) { look(-side * R(.6, .95), R(-.3, .1), .7); later(R(.9, 1.5), function () { look(side * R(.5, .95), R(-.2, .2), .65); }); return R(2.2, 3.2); }      // looks round the room
      if (r < .72) { look(R(-.25, .05), .85, .55); later(R(.5, .8), function () { look(R(.05, .3), .9, .55); }); return R(1.3, 2.2); }              // checks his notes
      if (r < .90) { tilt = side * R(5.5, 9); look(side * -.1, 0, .4); later(.12, function () { flick = {t: t, side: side, big: .7}; }); later(R(1.5, 2.4), function () { tilt = R(-2, 2); }); last.away = false; return R(2.0, 3.0); }      // curious
      look(side * .3, -.8, .5); return R(.8, 1.4);
    },
    working: function () {                                                                                                                         // reads down the page, line by line
      last.line = (last.line || 0) + 1;
      if (last.line > R(3, 6)) { last.line = 0; var up = rnd(); tilt = R(-3, 5); if (up < .6) { look(R(-.05, .1), -.02, .6); return R(1.1, 2.0); } look((up < .8 ? -1 : 1) * R(.3, .6), -.6, .5); return R(.9, 1.6); }      // looks up: at you, or thinking
      var x = -.55, y = .80 + .05 * last.line, d = 0; look(x, y, .74); att.hx = R(-.22, -.02);      // the eyes run along the line, the head stays nearly still
      while (x < .35) { x += R(.16, .3); d += R(.17, .34); (function (a) { later(d, function () { att.x = a; }); })(x); }
      if (rnd() < .25) later(d + .1, function () { last.nod = t; }); return d + R(.15, .4);
    },
    happy: function () {
      if (rnd() < .30 && t - since > 3) { act = {n: "joy", t: t}; return R(2.6, 3.6); }
      tilt = (last.side = -(last.side || 1)) * R(2.5, 6); look(R(-.12, .12), R(-.12, .05), .5); return R(1.0, 2.0);
    },
    worried: function () {
      last.w = !last.w; if (last.w) { look(R(-.1, .1), .05, .5); tilt = R(-5, -2); return R(1.3, 2.4); }
      var r = rnd(); if (r < .5) { look(R(-.2, .1), .8, .6); return R(.9, 1.7); }
      var sd = rnd() < .5 ? -1 : 1; look(sd * R(.4, .7), .15, .25); later(R(.35, .6), function () { look(-sd * R(.3, .6), .1, .25); }); return R(.9, 1.4);
    }
  };
  beats.wave = beats.idle;

  function setMood(m) {      // a wave always finishes, and ends in idle by itself
    if (MOODS.indexOf(m) < 0) m = "idle"; if (m === mood && m !== "wave" || m === "idle" && mood === "wave") return; clear(); act = null; mood = m; since = t; tilt = 0; last = {blinked: last.blinked};
    if (m === "happy") { act = {n: "joy", t: t}; look(0, -.05, .5); next.look = t + 2.4; }
    else if (m === "wave") { act = {n: "wave", t: t + .1}; look(0, -.03, .5); next.look = t + 3.6; }
    else if (m === "worried") { blink(t); look(0, .1, .5); next.look = t + 1.5; s.stretch.v -= .22; }
    else if (m === "working") { blink(t + .05); next.look = t + .1; }
    else { look(0, 0, .5); next.look = t + R(1, 2); }
  }

  function step(dt) {
    t += dt; var F = FEEL[mood], A = act ? t - act.t : -1, i;
    if (mood === "wave" && A > 3.5) { act = null; mood = "idle"; F = FEEL.idle; since = t; A = -1; }
    if (act && act.n === "joy" && A > 2.2) { act = null; A = -1; }
    for (i = 0; i < plan.length; i++) if (plan[i].t <= t) { var f = plan[i].f; plan.splice(i--, 1); f(); }
    if (t > next.look) next.look = t + beats[mood]();
    if (t > next.blink) { blink(t); if (rnd() < .16) blinks.push({t: t + .30, d: .9}); var gap = mood === "worried" ? .62 : mood === "working" ? 1.15 : 1; next.blink = t + gap * (1.8 + 5.4 * Math.pow(rnd(), 1.3)); }
    if (t > next.flick) { flick = {t: t, side: rnd() < .5 ? -1 : 1, big: R(.6, 1)}; next.flick = t + R(3, 9); }
    if (t > next.sniff) { sniffAt = t; next.sniff = t + R(7, 16); }
    if (t > next.lean) { lean = R(-1, 1); next.lean = t + R(4, 9); }

    // the pointer: he follows it while it moves, and loses interest after a while
    var fresh = 1 - ease(t - mouse.t, 1.4, 2.4), eager = mood === "working" ? .35 : mood === "worried" ? .6 : 1;
    mouse.bored = clamp(mouse.bored + (fresh > .5 ? dt / 9 : -dt / 5), 0, 1); mouse.w = (mouse.w || 0) + ((A < 0 || A > 3 ? fresh * eager * (1 - .75 * ease(mouse.bored, .7, 1)) : 0) - (mouse.w || 0)) * Math.min(1, dt * 7);
    var gx = att.x + (mouse.x - att.x) * mouse.w, gy = att.y + (mouse.y - att.y) * mouse.w, k = att.k + (.72 - att.k) * mouse.w, hx = att.hx === undefined ? gx : att.hx + (mouse.x - att.hx) * mouse.w;

    // breathing: in, out, a little rest
    breath += dt * F.breath / 3.7 * pace; if (breath >= 1) { breath -= 1; var sigh = rnd() < .10; pace = sigh ? .72 : R(.82, 1.2); fill = sigh ? 1.5 : R(.8, 1.12); }      // no two breaths the same, now and then a deep one
    var b = fill * (breath < .4 ? ease(breath, 0, .4) : 1 - ease(breath, .4, .86));
    // his whole body: a crouch before a jump for joy, then it rings itself out
    var push = 0, joy = 0, armT = 0, foreT = 0, hand = 0, rollAct = 0, yawAct = 0, dipAct = 0, openAct = 0, swayAct = 0;
    if (act && act.n === "joy") {
      push = keys(A, [[0, 0], [.13, -.050], [.20, -.052], [.33, .050], [.47, -.030], [.60, -.030], [.72, .032], [.86, -.012], [1.05, 0]]); joy = keys(A, [[.16, 0], [.27, 1], [1.30, 1], [1.52, 0]]);
      openAct = keys(A, [[.12, 0], [.30, .55], [1.3, .45], [2.0, 0]]); rollAct = keys(A, [[.2, 0], [.45, -4], [.8, 4], [1.3, -2], [1.9, 0]]); dipAct = keys(A, [[0, 0], [.16, 12], [.34, -14], [.5, 5], [.72, -9], [1.2, 0]]);
    }
    if (act && act.n === "wave") {
      // each swing has its own size and length: eager first, then easing off
      armT = keys(A, [[0, 0], [.20, 9], [.62, -104], [1.5, -112], [2.35, -104], [2.95, 0]]); hand = keys(A, [[.10, 0], [.50, 1], [2.45, 1], [2.90, 0]]);
      foreT = keys(A, [[.10, 0], [.55, -40], [.80, -76], [1.04, -26], [1.29, -74], [1.55, -32], [1.83, -68], [2.12, -40], [2.35, -50], [2.85, 0]]);
      rollAct = keys(A, [[.1, 0], [.25, -2], [.75, 6], [2.2, 5], [2.9, 0]]) + 1.2 * Math.sin((A - .55) * 11.8) * ease(A, .6, .8) * (1 - ease(A, 1.9, 2.4)); dipAct = keys(A, [[0, 0], [.22, 6], [.6, -7], [2.2, -4], [2.9, 0]]);
      push = keys(A, [[0, 0], [.20, -.020], [.50, .020], [.9, 0]]); openAct = keys(A, [[.3, 0], [.6, .35], [1.9, .25], [2.6, 0]]); swayAct = keys(A, [[0, 0], [.25, 5], [.8, -7], [2.2, -5], [3, 0]]); joy = keys(A, [[1.25, 0], [1.36, 1], [1.95, 1], [2.10, 0]]);
    }
    s.stretch.to(push, dt); s.sway.to(lean * 9 + 5 * drift(1, .16) + swayAct + hx * k * 3, dt);
    var nod = last.nod ? keys(t - last.nod, [[0, 0], [.14, 3.6], [.30, -1], [.46, 2.2], [.7, 0]]) : 0;

    // eyes go first, the head follows, then the eyes settle back
    var yaw = s.yaw.to(hx * k * 20 + yawAct + 1.8 * drift(2, .23) + 1.5 * restless(80), dt), pitch = s.pitch.to(gy * k * (gy > 0 ? 13 : 12) + nod + 1.0 * drift(3, .27) + 1.1 * restless(83) - b * .7 + Math.min(3.5, Math.abs(s.yaw.v) * .045), dt), v = s.yaw.v;
    var roll = s.roll.to(tilt + rollAct + hx * k * -2.4 + 2.2 * drift(4, .19) + 1.2 * restless(86) + s.sway.x * .16, dt); s.dip.to(F.dip + dipAct, dt);
    var tiny = {x: .05 * noise(t * 1.7, 31), y: .04 * noise(t * 1.4, 37)};
    s.gx.to(clamp(gx * 1.12 - yaw / 20 * .55 + tiny.x, -1, 1), dt); s.gy.to(clamp(gy * 1.12 - pitch / 13 * .5 + tiny.y, -1, 1), dt);

    // things that hang on the head: late, and a little past the mark
    var hyNow = s.dip.x - s.stretch.x * 380, vy = (hyNow - hy) / dt; hy = hyNow; var ev = s.ear.to(F.ear, dt), fl = flick ? (t - flick.t) : 9, wig = fl < .6 ? 15 * flick.big * Math.sin(fl * 27) * Math.exp(-fl * 6.5) : 0;
    var drag = clamp(-s.roll.v * .10 + v * .045, -16, 16), fall = clamp(vy * .030, -13, 13);
    s.earL.to(-ev * .9 + drag - fall + 1.5 * drift(6, .3), dt); s.earR.to(ev + drag + fall + 1.5 * drift(7, .3), dt); S.wigL = flick && flick.side < 0 ? wig : 0; S.wigR = flick && flick.side > 0 ? wig : 0;
    s.curl.to(clamp(-s.roll.v * .30 - v * .16 + s.sway.v * -.10, -26, 26) + fall * .9 + 2 * drift(8, .35), dt);
    var wagging = (F.tail > 1.4 ? 3.4 * (F.tail - 1) * Math.sin(t * (joy > .1 ? 12 : 8.2) + noise(t * .5, 41)) * (.6 + .4 * noise(t * .6, 43)) : 0);
    s.tail.to(4.2 * F.tail * drift(9, .21) - s.sway.x * .35 - s.roll.v * .03 + wagging * .8, dt); s.tip.to(-s.tail.v * .55 + 4 * drift(10, .33) + wagging, dt);

    // face
    var sm = s.smile.to(F.smile + openAct * .4 + (mouse.w > .3 && mood === "idle" ? .22 : 0) - (mood === "working" ? 0 : 0), dt); s.open.to(clamp(F.open + openAct, 0, 1), dt); s.wide.to(F.wide, dt); s.iris.to(F.iris, dt); s.tongue.to(F.tongue, dt); s.joy.to(joy, dt); s.slant.to(F.slant, dt);
    s.brow.to(F.brow + (gy < -.3 ? 5 : 0) + 5 * openAct, dt); s.up.to(F.up + .20 * Math.max(0, s.gy.x) + .02 * noise(t * .5, 47), dt); s.low.to(F.low + .05 * Math.max(0, s.gy.x), dt);
    // paper, arm, paw
    s.px.to(-s.sway.v * .12 + 1.6 * drift(11, .25), dt); s.py.to(-F.paper + b * -1.5 - vy * .012 + (mood === "working" ? 1.6 * drift(12, .4) : 0), dt); s.pr.to(-1.6 * drift(14, .22) - s.roll.v * .035 - (mood === "working" ? 1.6 : 0) - (hand > .1 ? 1.5 : 0), dt);
    s.arm.to(armT, dt); s.fore.to(foreT, dt); s.pawX.to(hand, dt); s.wrist.to(clamp(-s.fore.v * .075, -32, 32), dt); s.shoulder.to(-13 * hand, dt);
    var sn = t - sniffAt; S.sniff = sn < .9 ? Math.sin(sn * 36) * Math.sin(sn / .9 * Math.PI) : 0; s.wh.to(v * .05 + s.roll.v * .05 + 2 * drift(15, .5), dt);
    S.b = b; S.blink = lid(t);
  }

  var S = {};
  function pose(px) {
    var q = S.blink, j = clamp(s.joy.x, 0, 1), up = clamp(s.up.x, 0, 1), low = clamp(s.low.x, 0, .8), sm = clamp(s.smile.x, -1.2, 1.4), op = clamp(s.open.x, 0, 1), w = s.wide.x, h = clamp(s.pawX.x, 0, 1);
    up = Math.max(up + (1 - up) * q, j); low = Math.max(low + (.93 - low) * q, j); var one = noise(t * .3, 51) * .02;
    var cx = 408, wx = function (x) { return cx + (x - cx) * w * (1 + .07 * Math.max(sm, 0)); }, sad = Math.max(0, -sm), glad = Math.max(0, sm), nz = S.sniff * 2.4;
    var Lx = wx(343), Rx = wx(476), Ly = 503 - 7 * glad + 21 * sad, Ry = 489 - 6 * glad + 25 * sad, m1 = 536 + 6 * glad - 34 * sad, m2 = 541 + 5 * glad - 32 * sad, wob = 3.5 * sad;
    m1 -= 9 * op; m2 -= 9 * op; var o = op * 62;
    var tw = clamp(s.tongue.x, 0, 1.1) * (1 - Math.min(1, sad * 1.6)), tongue = op > .03 ? [398, 528 + o * .62 + 10 * (1 - op), .55 + .75 * Math.min(1, op * 1.6)] : [391, 536 + 2 * glad, tw];
    if (op > .03 && op < .2) { var f = (op - .03) / .17; tongue = [391 + 7 * f, 536 + 2 * glad + (528 + o * .62 + 10 * (1 - op) - 536) * f, tw + (.55 + .75 * Math.min(1, op * 1.6) - tw) * f]; }
    return {px: px, B: [S.b * 1.0 - .4, s.sway.x, s.stretch.x, 0], H: [s.yaw.x * D, s.pitch.x * D, s.roll.x * D, s.dip.x - 2.2 * S.b], F: [(s.earL.x + S.wigL) * D, (s.earR.x + S.wigR) * D, sm, op], W: [s.brow.x - 5 * q, s.brow.x - 5 * q, .05 * q + .07 * j + .02 * low, nz],
      tail: [s.tail.x * D, s.tip.x * D, 0, 0], paper: [s.px.x, s.py.x, s.pr.x * D, 0], arm: [s.arm.x * D, s.fore.x * D], shoulder: s.shoulder.x, paw: [586 + (645 - 586) * h, 893 + (944 - 893) * h, s.wrist.x * D, .88 + .30 * h], curl: s.curl.x * D,
      gaze: [s.gx.x * 17, s.gy.x * (s.gy.x > 0 ? 17 : 13), .6], iris: s.iris.x, lids: [[clamp(up + one, 0, 1), low], [clamp(up - one, 0, 1), low], j, s.slant.x * (1 - q)],
      lipU: [Lx, Ly, wx(372), m1 + wob, wx(420), m2 - wob, Rx, Ry], lipL: [Lx, Ly, wx(364) , m1 + o * 1.15 + 9 * op, wx(432), m2 + o * 1.15 + 9 * op, Rx, Ry], tongue: tongue.concat(op), under: [409 + nz * .5, 470 + nz, 408, 501 + 3 * sad - 4 * op],
      whisk: WHISKERS.reduce(function (a, _, n) { var sd = n < 3 ? 1 : -1, r = n % 3; a.push((s.wh.x + sd * (S.sniff * 3.2 * (1 - .2 * r) + 5 * sm * .5 - (sad * 3)) + 1.3 * noise(t * .7, 60 + n)) * D, (-sd * (3 + r) + s.wh.x * .8 + 1.5 * noise(t * .9, 70 + n)) * D); return a; }, [])};
  }
  return {step: function (dt) { for (var n = Math.max(1, Math.ceil(dt / .0085)), k = 0; k < n; k++) step(dt / n); }, pose: pose, mood: setMood, now: function () { return t; }, point: function (x, y) { mouse.x = clamp(x, -1, 1); mouse.y = clamp(y, -1, 1); mouse.t = t; },
    still: function (m) { setMood("idle"); setMood(m); act = null; if (m === "wave") { mood = "happy"; } next.look = t + 99; next.blink = t + 99; next.flick = t + 99; next.sniff = t + 99; blinks = []; clear(); look(m === "working" ? -.1 : 0, m === "working" ? .85 : 0, .55); for (var k = 0; k < 500; k++) step(.0085); }};
}

// ---------------- living on the page ----------------
var on = null, wanted = "idle", images = null, calm = window.matchMedia ? matchMedia("(prefers-reduced-motion: reduce)") : {matches: false};
function image(name) { return new Promise(function (ok, no) { var im = new Image(); im.onload = function () { ok(im); }; im.onerror = no; im.src = file(name); }); }
function load() { return images || (images = Promise.all([image("colour.jpg"), image("alpha.png")]).catch(function (e) { images = null; throw e; })); }

function Life(box, opt) {
  var me = this, canvas = document.createElement("canvas"), pen = null, actor = new Actor(opt.seed || (Date.now() % 1e9)), raf = 0, before = 0, seen = true, dead = false, slow = 0, step = 1000 / 30, limit = 900, stillImg = null, watch = [], ro = null;
  me.box = box; me.canvas = canvas; canvas.setAttribute("aria-hidden", "true"); canvas.style.cssText = "display:block;width:100%;height:100%;object-fit:contain;object-position:50% 100%;pointer-events:none;opacity:0;transition:opacity .35s";
  function size() {
    var w = box.clientWidth, h = box.clientHeight || w * VIEW[3] / VIEW[2]; if (!w || !h) return false; var scale = Math.min(w / VIEW[2], h / VIEW[3]), d = Math.min(window.devicePixelRatio || 1, 2), k = Math.min(1, limit / (scale * d * VIEW[3]));
    var cw = Math.max(2, Math.round(scale * d * k * VIEW[2])), ch = Math.max(2, Math.round(scale * d * k * VIEW[3])); if (canvas.width !== cw || canvas.height !== ch) { canvas.width = cw; canvas.height = ch; } return true;
  }
  function draw() { if (!size()) return; pen.draw(actor.pose(VIEW[3] / canvas.height)); if (canvas.style.opacity !== "1") canvas.style.opacity = "1"; }
  function frame(now) {
    raf = 0; if (dead || !awake()) return; raf = requestAnimationFrame(frame); var gone = now - before; if (gone < step - 4) return;
    // a computer that can't keep up gets a smaller, slower Stash rather than a hot fan
    if (before && gone < 1000) { slow = slow * .95 + (gone > step * 1.9 ? .05 : 0); if (slow > .6 && limit > 320) { limit *= .7; slow = 0; } else if (slow > .6 && step < 60) { step = 1000 / 15; slow = 0; } }
    before = now; actor.step(Math.min(gone, 100) / 1000); draw();
  }
  function awake() { return pen && seen && !document.hidden && !calm.matches && !opt.manual; }
  function go() { if (dead || !pen) return; if (calm.matches) { actor.still(wanted); draw(); } else if (awake() && !raf) { before = performance.now() - step; raf = requestAnimationFrame(frame); } }
  function listen(el, ev, fn, o) { el.addEventListener(ev, fn, o); watch.push(function () { el.removeEventListener(ev, fn, o); }); }
  function picture() {            // no WebGL: a finished picture for each mood
    pen = null; var im = stillImg || new Image(), show = function () { im.src = file("still-" + ({wave: "happy"}[wanted] || wanted) + ".png"); }; if (!stillImg) { stillImg = im; im.alt = ""; im.setAttribute("aria-hidden", "true"); im.style.cssText = canvas.style.cssText; im.style.opacity = "1"; }
    me.mood = show; return new Promise(function (ok) { im.onload = function () { if (canvas.parentNode) canvas.remove(); if (!dead && !im.parentNode) box.appendChild(im); ok(true); }; im.onerror = function () { canvas.remove(); im.remove(); ok(false); }; show(); });
  }
  me.mood = function (m) { if (calm.matches) go(); else actor.mood(m); };
  me.start = function () {
    box.appendChild(canvas);
    return load().then(function (im) {
      if (dead) return false;
      // drawn by the processor instead of a graphics chip: small and slow, so he costs little
      pen = Painter(canvas, false) || Painter(canvas, true); if (!pen) return picture(); if (pen.byHand) { limit = 280; step = 1000 / 15; } pen.load(im[0], im[1]);
      actor.mood(wanted); listen(document, "visibilitychange", go);
      listen(canvas, "webglcontextlost", function (e) { e.preventDefault(); pen = null; setTimeout(function () { if (!pen && !dead) picture(); }, 2500); }); listen(canvas, "webglcontextrestored", function () { if (stillImg || dead) return; try { pen = Painter(canvas, true); pen.load(im[0], im[1]); go(); } catch (e) { picture(); } });
      listen(window, "pointermove", function (e) { var r = canvas.getBoundingClientRect(); if (!r.width) return; actor.point((e.clientX - r.left - r.width * .48) / Math.max(260, innerWidth * .42), (e.clientY - r.top - r.height * .40) / Math.max(220, innerHeight * .45)); }, {passive: true});
      if (calm.addEventListener) listen(calm, "change", function () { if (!calm.matches) { actor = new Actor(Date.now() % 1e9); actor.mood(wanted); } go(); });
      if (window.IntersectionObserver) { var io = new IntersectionObserver(function (es) { seen = es[es.length - 1].isIntersecting; go(); }); io.observe(canvas); watch.push(function () { io.disconnect(); }); }
      if (window.ResizeObserver) { ro = new ResizeObserver(function () { if (pen && !dead && !raf) { if (calm.matches || opt.manual) draw(); else go(); } }); ro.observe(box); watch.push(function () { ro.disconnect(); }); }
      if (opt.manual) draw(); else go(); return true;
    }).catch(function () { return dead ? false : picture(); });
  };
  me.move = function (to) {      // the same Stash in another place: he doesn't start again
    if (ro) ro.unobserve(box); me.box = box = to; if (canvas.parentNode) box.appendChild(canvas); if (stillImg && stillImg.parentNode) box.appendChild(stillImg); if (ro) ro.observe(box); if (pen && (calm.matches || opt.manual)) draw(); else go();
  };
  me.stop = function () { dead = true; cancelAnimationFrame(raf); watch.forEach(function (f) { f(); }); var x = pen && pen.gl.getExtension("WEBGL_lose_context"); pen = null; if (x) x.loseContext(); canvas.remove(); if (stillImg) stillImg.remove(); };
  if (opt.manual) { me.step = function (dt) { actor.step(dt); draw(); }; me.point = actor.point; me.still = function (m) { actor.still(m); draw(); }; me.poseNow = function (change) { var p = actor.pose(VIEW[3] / canvas.height); if (change) change(p); pen.draw(p); return p; }; me.setLimit = function (n) { limit = n; }; }
}

window.Stash = {
  moods: MOODS.slice(),
  mount: function (element, options) { if (!element || !element.appendChild) return Promise.resolve(false); if (on && !on.failed && !options) { if (on.box !== element) on.move(element); return on.ready; } if (on) on.stop(); on = new Life(element, options || {}); var me = on; return me.ready = me.start().then(function (ok) { me.failed = !ok; return ok; }); },
  mood: function (name) { wanted = MOODS.indexOf(name) < 0 ? "idle" : name; if (on) on.mood(wanted); },
  unmount: function () { if (on) on.stop(); on = null; }
};
Object.defineProperty(window.Stash, "_puppet", {get: function () { return on; }});      // for the tests, which step him by hand
})();
