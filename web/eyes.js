// What the robot sees, drawn from where its eyes are, or from behind a mirror, and sent to the server when it asks.
import * as THREE from 'three';

const WIDE = 800, HIGH = 600, ACROSS = 60;      // pixels, and degrees from left to right
const RAD = Math.PI / 180;
const eyes = new THREE.PerspectiveCamera(2 * Math.atan(Math.tan(ACROSS / 2 * RAD) * HIGH / WIDE) / RAD, WIDE / HIGH, 0.05, 60);

/** The other way round, as a mirror shows things. */
function flipped(picture) {
  const page = Object.assign(document.createElement('canvas'), { width: WIDE, height: HIGH }), g = page.getContext('2d');
  g.translate(WIDE, 0);
  g.scale(-1, 1);
  g.drawImage(picture, 0, 0);
  return page;
}

/**
 * A picture of the room from the robot's eyes. `behind` is how many seconds ago the page last drew, as it may be in the background.
 * For a `mirror` the eyes are as far behind the glass as the robot is in front of it, and `near`
 * and `hide` leave out what is behind the glass and what stands against that wall.
 */
export function see({ eye, heading, pitch, mirror, near, hide = [] }, { renderer, scene, camera, room, robot, objects }, behind) {
  eyes.position.set(eye[0], eye[2], -eye[1]);
  eyes.rotation.set(pitch * RAD, -heading * RAD, 0, 'YXZ');
  eyes.near = mirror ? near : 0.05;
  eyes.updateProjectionMatrix();
  eyes.updateMatrixWorld();
  const size = renderer.getSize(new THREE.Vector2()), ratio = renderer.getPixelRatio();
  for (let left = Math.min(behind, 6); left > 0.05; left -= 0.1) {
    robot.update(0.1);
    objects.update(0.1);
    room.update(camera, robot.position, 0.1);
  }
  const open = room.surfaces.map(surface => surface.material.uniforms.open.value);
  const hidden = hide.map(id => objects.things.get(id)).filter(thing => thing?.visible);
  robot.visible = Boolean(mirror);
  for (const thing of hidden) thing.visible = false;
  try {
    // Drawn on the page's own canvas and put back at once, before the screen is refreshed.
    renderer.setPixelRatio(1);
    renderer.setSize(WIDE, HIGH, false);
    room.update(eyes, robot.position, 1);
    // A mirror's eyes are outside the room, where the walls would turn see-through.
    if (mirror) for (const surface of room.surfaces) surface.material.uniforms.open.value = 0;
    renderer.render(scene, eyes);
    return (mirror ? flipped(renderer.domElement) : renderer.domElement).toDataURL('image/jpeg', 0.86);
  } finally {
    robot.visible = true;
    for (const thing of hidden) thing.visible = true;
    room.surfaces.forEach((surface, i) => { surface.material.uniforms.open.value = open[i]; });
    renderer.setPixelRatio(ratio);
    renderer.setSize(size.x, size.y, false);
    room.update(camera, robot.position, 0);
    renderer.render(scene, camera);
  }
}
