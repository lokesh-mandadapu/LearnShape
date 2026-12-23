import { useEffect, useRef } from "react";

type Particle = {
  x: number;
  y: number;
  baseX: number;
  baseY: number;
  vx: number;
  vy: number;
  radius: number;
  alpha: number;
};

export default function ParticleBackground() {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reducedMotion) {
      return;
    }

    const context = canvas.getContext("2d");
    if (!context) return;

    let width = 0;
    let height = 0;
    let animationFrame = 0;
    let particles: Particle[] = [];
    const pointer = { x: -1000, y: -1000, targetX: -1000, targetY: -1000, active: false };

    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = window.innerWidth;
      height = window.innerHeight;
      canvas.width = Math.floor(width * dpr);
      canvas.height = Math.floor(height * dpr);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      context.setTransform(dpr, 0, 0, dpr, 0, 0);

      const count = Math.max(52, Math.min(180, Math.floor((width * height) / 12500)));
      particles = Array.from({ length: count }, () => {
        const x = Math.random() * width;
        const y = Math.random() * height;
        return {
          x,
          y,
          baseX: x,
          baseY: y,
          vx: (Math.random() - 0.5) * 0.12,
          vy: (Math.random() - 0.5) * 0.12,
          radius: 0.75 + Math.random() * 1.35,
          alpha: 0.24 + Math.random() * 0.36,
        };
      });
    };

    const onPointerMove = (event: PointerEvent) => {
      pointer.targetX = event.clientX;
      pointer.targetY = event.clientY;
      pointer.active = true;
    };

    const onPointerLeave = () => {
      pointer.active = false;
    };

    const draw = () => {
      context.clearRect(0, 0, width, height);
      pointer.x += (pointer.targetX - pointer.x) * 0.24;
      pointer.y += (pointer.targetY - pointer.y) * 0.24;

      if (pointer.active) {
        const glow = context.createRadialGradient(pointer.x, pointer.y, 0, pointer.x, pointer.y, 190);
        glow.addColorStop(0, "rgba(91, 225, 255, 0.12)");
        glow.addColorStop(0.42, "rgba(122, 102, 255, 0.055)");
        glow.addColorStop(1, "rgba(122, 102, 255, 0)");
        context.fillStyle = glow;
        context.fillRect(pointer.x - 190, pointer.y - 190, 380, 380);
        context.beginPath();
        context.arc(pointer.x, pointer.y, 166, 0, Math.PI * 2);
        context.strokeStyle = "rgba(107, 219, 255, 0.13)";
        context.lineWidth = 1;
        context.stroke();
      }

      for (const particle of particles) {
        particle.baseX += particle.vx;
        particle.baseY += particle.vy;

        if (particle.baseX < -10) particle.baseX = width + 10;
        if (particle.baseX > width + 10) particle.baseX = -10;
        if (particle.baseY < -10) particle.baseY = height + 10;
        if (particle.baseY > height + 10) particle.baseY = -10;

        let targetX = particle.baseX;
        let targetY = particle.baseY;

        if (pointer.active) {
          const dx = particle.baseX - pointer.x;
          const dy = particle.baseY - pointer.y;
          const distance = Math.sqrt(dx * dx + dy * dy);
          const influence = 180;

          if (distance < influence) {
            const force = (1 - distance / influence) * 68;
            const safeDistance = Math.max(distance, 1);
            targetX += (dx / safeDistance) * force;
            targetY += (dy / safeDistance) * force;
          }
        }

        particle.x += (targetX - particle.x) * 0.045;
        particle.y += (targetY - particle.y) * 0.045;

        context.beginPath();
        context.arc(particle.x, particle.y, particle.radius, 0, Math.PI * 2);
        context.shadowBlur = particle.radius > 1.5 ? 7 : 3;
        context.shadowColor = "rgba(76, 207, 255, 0.6)";
        context.fillStyle = `rgba(113, 207, 255, ${particle.alpha})`;
        context.fill();
      }
      context.shadowBlur = 0;

      animationFrame = window.requestAnimationFrame(draw);
    };

    resize();
    window.addEventListener("resize", resize);
    window.addEventListener("pointermove", onPointerMove, { passive: true });
    document.documentElement.addEventListener("pointerleave", onPointerLeave);
    draw();

    return () => {
      window.cancelAnimationFrame(animationFrame);
      window.removeEventListener("resize", resize);
      window.removeEventListener("pointermove", onPointerMove);
      document.documentElement.removeEventListener("pointerleave", onPointerLeave);
    };
  }, []);

  return <canvas ref={canvasRef} className="particle-background" aria-hidden="true" />;
}
