// Visionneuse 3D locale (Phase 3) - Three.js vendu en local, 100% hors-ligne.
// Charge le dernier GLB genere (worker CAD), grille en mm,
// mesure de distance par 2 clics, plan de coupe Z reglable.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

const container = document.getElementById('viewport');
const info = document.getElementById('viewerInfo');
const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setPixelRatio(window.devicePixelRatio);
renderer.localClippingEnabled = true;
container.appendChild(renderer.domElement);

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0d1015);
const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 10000);
camera.position.set(120, 110, 160);

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;

scene.add(new THREE.AmbientLight(0xffffff, 0.75));
const sun = new THREE.DirectionalLight(0xffffff, 1.6);
sun.position.set(120, 200, 90);
scene.add(sun);
const fill = new THREE.DirectionalLight(0x9fc7e8, 0.5);
fill.position.set(-120, 40, -90);
scene.add(fill);

// Grille mm: 200 mm de cote, divisions de 10 mm
const grid = new THREE.GridHelper(200, 20, 0x3a5a7a, 0x232a35);
scene.add(grid);
const axes = new THREE.AxesHelper(30);
scene.add(axes);

// Plan de coupe (ne garde que z <= constante)
const clipPlane = new THREE.Plane(new THREE.Vector3(0, 0, -1), 100000);

let current = null;
let measureMode = false;
let measurePoints = [];
let measureLine = null;

function resize() {
  const w = container.clientWidth, h = container.clientHeight;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}
window.addEventListener('resize', resize);
resize();

function applyClip(obj) {
  obj.traverse(o => {
    if (o.isMesh && o.material) {
      o.material.clippingPlanes = [clipPlane];
      o.material.clipShadows = true;
    }
  });
}

async function loadLatestGlb() {
  info.textContent = 'Chargement du dernier modele GLB...';
  const projects = await (await fetch('/api/projects')).json();
  for (const p of projects) {
    const docs = await (await fetch(`/api/projects/${p.id}/documents`)).json();
    const glb = docs.find(d => d.kind === 'GLB');
    if (!glb) continue;
    const url = `/api/documents/${glb.id}/file`;
    const gltf = await new GLTFLoader().loadAsync(url);
    if (current) scene.remove(current);
    current = gltf.scene;
    scene.add(current);
    // materiaux lisibles si le GLB n'en apporte pas
    current.traverse(o => {
      if (o.isMesh && (!o.material || Object.keys(o.material).length === 0)) {
        o.material = new THREE.MeshStandardMaterial({ color: 0x7db8e8, metalness: 0.25, roughness: 0.55 });
      }
    });
    applyClip(current);
    const box = new THREE.Box3().setFromObject(current);
    const size = box.getSize(new THREE.Vector3());
    const center = box.getCenter(new THREE.Vector3());
    // repere du centre de la boite englobante (approximation affiche comme telle)
    const marker = new THREE.Mesh(
      new THREE.SphereGeometry(Math.max(size.length() * 0.012, 0.8), 12, 12),
      new THREE.MeshBasicMaterial({ color: 0xffaa33 })
    );
    marker.position.copy(center);
    marker.name = 'centre_bbox';
    current.add(marker); // coords monde approximees via le groupe racine a l'origine
    marker.position.copy(center);
    controls.target.copy(center);
    const dist = Math.max(size.x, size.y, size.z) * 2.2 || 100;
    camera.position.set(center.x + dist * 0.75, center.y + dist * 0.55, center.z + dist);
    camera.lookAt(center);
    info.textContent = `${glb.filename} — dimensions ${size.x.toFixed(1)} x ${size.y.toFixed(1)} x ${size.z.toFixed(1)} mm — centre bbox (${center.x.toFixed(1)}, ${center.y.toFixed(1)}, ${center.z.toFixed(1)})`;
    return;
  }
  info.textContent = 'Aucun modele GLB pour le moment : genere une piece (Piece 3D parametrique) puis recharge.';
}

document.getElementById('loadGlbBtn').addEventListener('click', () => loadLatestGlb().catch(e => info.textContent = 'Erreur visionneuse: ' + e.message));
document.getElementById('measureBtn').addEventListener('click', ev => {
  measureMode = !measureMode;
  measurePoints = [];
  if (measureLine) { scene.remove(measureLine); measureLine = null; }
  ev.currentTarget.classList.toggle('active', measureMode);
  info.textContent = measureMode ? 'Mesure : clique 2 points sur le modele.' : 'Mesure desactivee.';
});
document.getElementById('clipRange').addEventListener('input', ev => {
  clipPlane.constant = parseFloat(ev.target.value);
  document.getElementById('clipVal').textContent = ev.target.value + ' mm';
});

const raycaster = new THREE.Raycaster();
renderer.domElement.addEventListener('pointerdown', ev => {
  if (!measureMode || !current) return;
  const rect = renderer.domElement.getBoundingClientRect();
  const nx = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
  const ny = -((ev.clientY - rect.top) / rect.height) * 2 + 1;
  raycaster.setFromCamera(new THREE.Vector2(nx, ny), camera);
  const hits = raycaster.intersectObject(current, true).filter(h => h.object.type === 'Mesh' && h.object.name !== 'centre_bbox');
  if (!hits.length) return;
  measurePoints.push(hits[0].point.clone());
  if (measurePoints.length === 2) {
    const [a, b] = measurePoints;
    const d = a.distanceTo(b);
    const geo = new THREE.BufferGeometry().setFromPoints([a, b]);
    if (measureLine) scene.remove(measureLine);
    measureLine = new THREE.Line(geo, new THREE.LineBasicMaterial({ color: 0xffaa33 }));
    scene.add(measureLine);
    info.textContent = `Distance : ${d.toFixed(2)} mm — points (${a.x.toFixed(1)}, ${a.y.toFixed(1)}, ${a.z.toFixed(1)}) -> (${b.x.toFixed(1)}, ${b.y.toFixed(1)}, ${b.z.toFixed(1)})`;
    measurePoints = [];
  } else {
    info.textContent = 'Mesure : 1er point selectionne, clique le 2e.';
  }
});

function animate() {
  requestAnimationFrame(animate);
  controls.update();
  renderer.render(scene, camera);
}
animate();
loadLatestGlb().catch(() => { info.textContent = 'Visionneuse prete. Genere un GLB puis clique "Charger le modele".'; });
