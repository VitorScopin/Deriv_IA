import * as THREE from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';
export function office(el){
 const scene=new THREE.Scene();scene.background=new THREE.Color(0x101823);
 const camera=new THREE.PerspectiveCamera(45,1,.1,100);camera.position.set(12,11,14);
 const renderer=new THREE.WebGLRenderer({antialias:true});renderer.setPixelRatio(Math.min(devicePixelRatio,1.8));el.append(renderer.domElement);
 const controls=new OrbitControls(camera,renderer.domElement);controls.target.set(0,0,0);controls.enableDamping=true;controls.maxPolarAngle=Math.PI*.48;
 scene.add(new THREE.HemisphereLight(0xc9e6ff,0x30303c,2.5));const light=new THREE.DirectionalLight(0xffffff,2);light.position.set(3,8,5);scene.add(light);
 const box=(w,h,d,x,y,z,color)=>{const m=new THREE.Mesh(new THREE.BoxGeometry(w,h,d),new THREE.MeshStandardMaterial({color}));m.position.set(x,y,z);scene.add(m);return m};
 box(12,.25,9,0,-.15,0,0x253348);box(12,.8,.15,0,.4,-4.5,0x33465e);box(.15,.8,9,-6,.4,0,0x33465e);
 const names=['NEXUS','ATLAS','ORION','FORGE'],colors=[0x60a5fa,0x2dd4bf,0xa78bfa,0xfbbf24];
 names.forEach((name,i)=>{const x=i%2?3:-3,z=i<2?-2.2:2.2,c=colors[i];
 box(5,.08,3.6,x,.04,z,0x1b2838);box(2.7,.15,1.1,x,.9,z,0x42536b);
 for(const dx of [-1.1,1.1])box(.13,.8,.85,x+dx,.45,z,0x64748b);
 box(.85,.55,.09,x,1.27,z-.25,c);box(.6,.13,.6,x,.45,z+1,0x64748b);
 const agent=new THREE.Mesh(new THREE.CapsuleGeometry(.22,.45,5,12),new THREE.MeshStandardMaterial({color:c}));agent.position.set(x,.95,z+1);scene.add(agent);
 const cv=document.createElement('canvas');cv.width=256;cv.height=64;const ctx=cv.getContext('2d');ctx.fillStyle='#101823';ctx.fillRect(0,0,256,64);ctx.fillStyle='#ffffff';ctx.font='bold 28px sans-serif';ctx.textAlign='center';ctx.fillText(name,128,42);const label=new THREE.Sprite(new THREE.SpriteMaterial({map:new THREE.CanvasTexture(cv)}));label.position.set(x,2.15,z);label.scale.set(2,.5,1);scene.add(label);
 });
 const resize=()=>{const w=el.clientWidth,h=el.clientHeight;if(w&&h){renderer.setSize(w,h);camera.aspect=w/h;camera.updateProjectionMatrix()}};new ResizeObserver(resize).observe(el);resize();renderer.setAnimationLoop(()=>{controls.update();renderer.render(scene,camera)});
}
