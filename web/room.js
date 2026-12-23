import * as THREE from 'three';

// Room metres to three.js: x stays x, y (north) becomes -z, height is y.
export const HALF = 5, HEIGHT = 4;
export const MAX_LAMPS = 8, MAX_SPOTS = 6;  // must match the limits in catalogue.py

const vertexShader = `
  varying vec2 vMetres;
  varying vec3 vWorld;
  void main() {
    vMetres = position.xy;
    vec4 world = modelMatrix * vec4(position, 1.0);
    vWorld = world.xyz;
    gl_Position = projectionMatrix * viewMatrix * world;
  }`;

const fragmentShader = `
  uniform float open;     // 0 = solid surface, 1 = see-through
  uniform vec3 robot;
  uniform float isFloor;
  uniform vec3 inward;
  uniform vec3 lampAt[${MAX_LAMPS}];
  uniform vec3 lampColour[${MAX_LAMPS}];
  uniform vec4 standAt[${MAX_LAMPS}];    // the tabletop a lamp stands on: x, height, z, rotation
  uniform vec2 standHalf[${MAX_LAMPS}];  // half its width and depth, 0 if it stands on the floor
  uniform vec3 spotAt[${MAX_SPOTS}];
  uniform vec3 spotAim[${MAX_SPOTS}];
  uniform vec3 spotColour[${MAX_SPOTS}];
  uniform vec2 spotEdge[${MAX_SPOTS}];
  varying vec2 vMetres;
  varying vec3 vWorld;

  /** How much of a lamp's light gets past the tabletop it stands on. */
  float pastTable(int i) {
    float t = (standAt[i].y - vWorld.y) / (lampAt[i].y - vWorld.y);
    if (standHalf[i].x <= 0.0 || t <= 0.0 || t >= 1.0) return 1.0;
    vec2 p = mix(vWorld.xz, lampAt[i].xz, t) - standAt[i].xz;
    float c = cos(standAt[i].w), s = sin(standAt[i].w);
    vec2 edge = abs(vec2(c * p.x - s * p.y, s * p.x + c * p.y)) - standHalf[i];
    return smoothstep(-0.03, 0.05, max(edge.x, edge.y));
  }

  void main() {
    vec2 toLine = abs(fract(vMetres + 0.5) - 0.5);
    vec2 px = fwidth(vMetres);
    vec2 core = 1.0 - smoothstep(vec2(0.008), vec2(0.008) + px * 1.3, toLine);
    // Thin the lines once they are narrower than a pixel, so distant grid doesn't shimmer.
    core *= clamp(0.03 / px, 0.35, 1.0);
    float line = max(core.x, core.y);
    float glow = max(exp(-toLine.x * 26.0), exp(-toLine.y * 26.0));
    vec3 colour = vec3(0.05, 0.42, 1.0) * line + vec3(0.0, 0.16, 0.55) * glow * 0.42;
    colour += vec3(0.08) * line * line;
    if (isFloor > 0.5) {
      float d = distance(vWorld.xz, robot.xz);
      colour += vec3(0.0, 0.05, 0.13) * exp(-d * d * 0.9);
      colour *= 1.0 - 0.75 * exp(-d * d * 18.0);
    }
    // Soft pools where lights fall on the black surfaces.
    vec3 pool = vec3(0.0);
    for (int i = 0; i < ${MAX_LAMPS}; i++) {
      vec3 to = lampAt[i] - vWorld;
      float d2 = dot(to, to);
      pool += lampColour[i] * 0.7 * max(dot(inward, to) / sqrt(d2 + 0.0001), 0.0) / (d2 * 0.9 + 0.3) * pastTable(i);
    }
    for (int i = 0; i < ${MAX_SPOTS}; i++) {
      vec3 from = vWorld - spotAt[i];
      float inside = smoothstep(spotEdge[i].x, spotEdge[i].y, dot(normalize(from + vec3(0.0, -0.0001, 0.0)), spotAim[i]));
      pool += spotColour[i] * 0.42 * inside * max(-dot(inward, normalize(from + vec3(0.0, -0.0001, 0.0))), 0.0);
    }
    colour += pool;
    float alpha = mix(1.0, line * 0.16, open);
    gl_FragColor = vec4(colour, alpha);
  }`;

export class Room extends THREE.Group {
  constructor() {
    super();
    const h = HEIGHT / 2, half = Math.PI / 2;
    this.robotPosition = { value: new THREE.Vector3() };
    const list = (n, make) => ({ value: Array.from({ length: n }, make) }), vec = () => new THREE.Vector3(), colour = () => new THREE.Color(0);
    this.lights = {
      lampAt: list(MAX_LAMPS, vec), lampColour: list(MAX_LAMPS, colour),
      standAt: list(MAX_LAMPS, () => new THREE.Vector4()), standHalf: list(MAX_LAMPS, () => new THREE.Vector2()),
      spotAt: list(MAX_SPOTS, vec), spotAim: list(MAX_SPOTS, () => new THREE.Vector3(0, -1, 0)), spotColour: list(MAX_SPOTS, colour),
      spotEdge: list(MAX_SPOTS, () => new THREE.Vector2(0.9, 0.95)),
    };
    this.surfaces = [
      this.surface('floor', 10, 10, [0, 0, 0], [-half, 0, 0]),
      this.surface('ceiling', 10, 10, [0, HEIGHT, 0], [half, 0, 0]),
      this.surface('north', 10, HEIGHT, [0, h, -HALF], [0, 0, 0]),
      this.surface('south', 10, HEIGHT, [0, h, HALF], [0, Math.PI, 0]),
      this.surface('east', 10, HEIGHT, [HALF, h, 0], [0, -half, 0]),
      this.surface('west', 10, HEIGHT, [-HALF, h, 0], [0, half, 0]),
    ];
    this.add(...this.surfaces);
  }

  surface(name, width, height, position, rotation) {
    const material = new THREE.ShaderMaterial({
      vertexShader, fragmentShader, transparent: true, side: THREE.DoubleSide,
      uniforms: { open: { value: 0 }, robot: this.robotPosition, isFloor: { value: name === 'floor' ? 1 : 0 },
        inward: { value: new THREE.Vector3() }, ...this.lights },
    });
    const mesh = new THREE.Mesh(new THREE.PlaneGeometry(width, height), material);
    mesh.name = name;
    mesh.position.set(...position);
    mesh.rotation.set(...rotation);
    mesh.updateMatrixWorld();
    mesh.userData.inward = new THREE.Vector3(0, 0, 1).applyQuaternion(mesh.quaternion);
    material.uniforms.inward.value.copy(mesh.userData.inward);
    return mesh;
  }

  update(camera, robot, dt) {
    this.robotPosition.value.copy(robot);
    for (const mesh of this.surfaces) {
      // A surface opens up when the camera is on its outside.
      const outside = camera.position.clone().sub(mesh.position).dot(mesh.userData.inward) < 0.05;
      const open = mesh.material.uniforms.open;
      open.value += ((outside ? 1 : 0) - open.value) * Math.min(1, dt * 8);
      mesh.material.depthWrite = open.value < 0.5;
      mesh.renderOrder = outside ? 10 : -1;
    }
  }
}
