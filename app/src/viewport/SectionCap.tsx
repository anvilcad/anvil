import { useMemo } from 'react';
import * as THREE from 'three';

/**
 * Closes a cut solid by drawing its BACK faces, flat, in the cap colour with
 * screen-space hatching. Looking into a cut, the first thing a ray meets
 * inside the material is the far wall's back face, so painting those reads
 * as a solid section; a hollow's inner wall is a front face and stays shaded.
 *
 * This replaced a stencil cap (back faces +1, front faces -1, cap where
 * non-zero): on real tessellations, solid parts showed random specks where
 * the count came out 0 (walkthrough take, screen 178), while this needs
 * nothing from the mesh beyond consistent winding.
 */
export function SectionCap({ geometry, clip, color }: { geometry: THREE.BufferGeometry; clip: THREE.Plane[]; color: string }) {
  const mat = useMemo(() => {
    const m = new THREE.MeshBasicMaterial({ color, side: THREE.BackSide, clippingPlanes: clip });
    m.onBeforeCompile = (shader) => {
      shader.fragmentShader = shader.fragmentShader.replace(
        '#include <dithering_fragment>',
        `#include <dithering_fragment>
        // 45 degree hatch fixed to the screen: 3 px dark line every 11 px
        if (mod(gl_FragCoord.x + gl_FragCoord.y, 11.0) < 3.0) gl_FragColor.rgb *= 0.62;`,
      );
    };
    m.customProgramCacheKey = () => 'section-cap-hatch';
    return m;
  }, [color, clip]);
  return <mesh geometry={geometry} material={mat} raycast={() => null} />;
}
