import { useEffect, useRef } from "react";
import Phaser from "phaser";

type GameMode = "quiz_challenge" | "car_racer" | "escape_room" | "boss_battle";
type Outcome = { id: number; correct: boolean } | null;
export type ArcadeState = {
  checkpoint_count?: number;
  player_x?: number;
  player_y?: number;
  distance?: number;
  room_index?: number;
  lives?: number;
  boss_health?: number;
  combo?: number;
  checkpoint_ready?: boolean;
};

type Props = {
  mode: GameMode;
  level: number;
  questionCount: number;
  outcome: Outcome;
  continueToken: number;
  soundEnabled: boolean;
  musicEnabled: boolean;
  initialState: ArcadeState;
  onCheckpoint: (state: ArcadeState) => void;
};

class ArcadeScene extends Phaser.Scene {
  private mode: GameMode;
  private level: number;
  private bossDamage: number;
  private reducedMotion: boolean;
  private initialState: ArcadeState = {};
  private player!: Phaser.GameObjects.Container;
  private roomDoor?: Phaser.GameObjects.Rectangle;
  private cursors!: Phaser.Types.Input.Keyboard.CursorKeys;
  private keys!: Record<string, Phaser.Input.Keyboard.Key>;
  private obstacles: Phaser.GameObjects.Rectangle[] = [];
  private projectiles: Phaser.GameObjects.Rectangle[] = [];
  private targets: Phaser.GameObjects.Arc[] = [];
  private roadMarks: Phaser.GameObjects.Rectangle[] = [];
  private roomObjects: Phaser.GameObjects.GameObject[] = [];
  private distance = 0;
  private nextSpawn = 0;
  private checkpointDistance = 0;
  private awaitingAnswer = false;
  private checkpointCount = 0;
  private lives = 3;
  private bossHealth = 100;
  private roomTheme = 0;
  private combo = 0;
  private hud!: Phaser.GameObjects.Text;
  private hint!: Phaser.GameObjects.Text;
  private soundEnabled = false;
  private musicEnabled = false;
  private musicEvent?: Phaser.Time.TimerEvent;

  constructor(
    mode: GameMode,
    level: number,
    questionCount: number,
    reducedMotion: boolean,
    initialState: ArcadeState,
  ) {
    super({ key: "LearnShapeArcade" });
    this.mode = mode;
    this.level = level;
    this.bossDamage = Math.ceil(100 / Math.max(1, questionCount));
    this.reducedMotion = reducedMotion;
    this.initialState = initialState;
    this.distance = initialState.distance || 0;
    this.checkpointDistance = this.distance;
    this.checkpointCount = initialState.checkpoint_count || 0;
    this.lives = initialState.lives ?? 3;
    this.bossHealth = initialState.boss_health ?? 100;
    this.roomTheme = initialState.room_index || 0;
    this.combo = initialState.combo || 0;
    this.awaitingAnswer = Boolean(initialState.checkpoint_ready);
  }

  create() {
    const { width, height } = this.scale;
    this.cameras.main.setBackgroundColor("#070b13");
    this.cameras.main.setBounds(0, 0, width, height);
    this.cursors = this.input.keyboard!.createCursorKeys();
    this.keys = this.input.keyboard!.addKeys("W,A,S,D,SPACE,E") as Record<string, Phaser.Input.Keyboard.Key>;
    this.hud = this.add.text(18, 14, "", {
      color: "#b9d1e6",
      fontFamily: "DM Sans, sans-serif",
      fontSize: "13px",
      fontStyle: "bold",
    }).setDepth(10);
    this.hint = this.add.text(width / 2, height - 18, "", {
      color: "#8ba0b8",
      fontFamily: "DM Sans, sans-serif",
      fontSize: "12px",
      align: "center",
    }).setOrigin(0.5).setDepth(10);

    this.createPlayer();
    this.createModeScene();
    if (this.mode === "car_racer" && this.distance >= 900) {
      this.checkpointDistance = Math.floor(this.distance / 900) * 900;
    }
    this.input.on("pointermove", (pointer: Phaser.Input.Pointer) => {
      if (pointer.isDown && !this.awaitingAnswer) this.movePlayer(pointer.x, pointer.y);
    });
    this.input.on("pointerdown", (pointer: Phaser.Input.Pointer) => this.handlePointer(pointer.x, pointer.y));
    this.updateHud();
  }

  private createPlayer() {
    const { width, height } = this.scale;
    const restoredRoom = this.mode === "escape_room" && (this.initialState.room_index || 0) > 0;
    const defaultX = restoredRoom ? width * 0.2 : width / 2;
    const defaultY = this.mode === "escape_room" ? height * 0.66 : height * 0.78;
    const color = this.mode === "car_racer" ? 0x7d69ff : this.mode === "boss_battle" ? 0x50e1ff : 0x67e9c2;
    const textureKey = `player-${this.mode}`;
    const artwork = this.add.graphics();
    artwork.fillStyle(color, 1);
    if (this.mode === "car_racer") {
      artwork.fillRoundedRect(7, 5, 34, 46, 9);
      artwork.fillStyle(0xe9f7ff, 0.92).fillRoundedRect(15, 13, 18, 14, 5);
      artwork.fillStyle(0x161b2b, 1).fillRoundedRect(3, 15, 5, 12, 2);
      artwork.fillRoundedRect(40, 15, 5, 12, 2);
    } else {
      artwork.fillTriangle(24, 3, 3, 50, 24, 43);
      artwork.fillTriangle(24, 3, 24, 43, 45, 50);
      artwork.fillStyle(0xe9f7ff, 0.9).fillCircle(24, 25, 6);
      artwork.fillStyle(0xff81c8, 0.95).fillTriangle(15, 47, 24, 55, 33, 47);
    }
    artwork.generateTexture(textureKey, 48, 56);
    artwork.destroy();
    this.player = this.add.container(
      Phaser.Math.Clamp(restoredRoom ? defaultX : this.initialPosition("player_x", defaultX), 30, width - 30),
      Phaser.Math.Clamp(restoredRoom ? defaultY : this.initialPosition("player_y", defaultY), height * 0.36, height * 0.86),
    ).setDepth(4);
    const sprite = this.add.sprite(0, 0, textureKey).setDisplaySize(36, 44);
    this.player.add(sprite);
    if (!this.reducedMotion) {
      this.tweens.add({
        targets: sprite,
        scaleY: 0.94,
        duration: 450,
        yoyo: true,
        repeat: -1,
        ease: "Sine.easeInOut",
      });
    }
  }

  private createModeScene() {
    const { width, height } = this.scale;
    if (this.mode === "car_racer") {
      this.drawRoad();
      this.hint.setText("STEER: ← → / A D    ACCELERATE: ↑ / W    DRAG TO STEER");
    } else if (this.mode === "escape_room") {
      this.drawRoom();
      this.hint.setText("EXPLORE: ARROWS / W A S D    INTERACT: E / TAP THE LOCK");
    } else if (this.mode === "boss_battle") {
      this.drawBoss();
      this.hint.setText("MOVE: ← → / A D    STRIKE: SPACE / TAP THE BOSS");
    } else {
      this.drawQuizArena();
      this.hint.setText("MOVE: ← → / A D    FIRE: SPACE / TAP A TARGET");
    }

    if (this.mode === "quiz_challenge") this.spawnTarget();
  }

  private initialPosition(key: "player_x" | "player_y", fallback: number) {
    return typeof this.initialState[key] === "number" ? this.initialState[key]! : fallback;
  }

  private drawRoad() {
    const { width, height } = this.scale;
    this.add.rectangle(width / 2, height / 2, width * 0.68, height, 0x111c2c);
    this.add.rectangle(width * 0.16, height / 2, 4, height, 0x59dfff, 0.6);
    this.add.rectangle(width * 0.84, height / 2, 4, height, 0x59dfff, 0.6);
    this.add.rectangle(width / 2, 48, width * 0.68, 8, 0xe9f3ff, 0.8);
    for (let index = 0; index < 18; index++) {
      if (index % 2 === 0) {
        this.add.rectangle(width * 0.16 + index * width * 0.68 / 18 + width * 0.68 / 36, 48, width * 0.68 / 36, 8, 0x101725);
      }
    }
    this.add.text(width / 2, 28, "FINISH", {
      color: "#b3d2ee", fontSize: "9px", fontStyle: "bold", letterSpacing: 2,
    }).setOrigin(0.5);
    for (let i = 0; i < 7; i++) {
      this.roadMarks.push(this.add.rectangle(width / 2, i * 70, 5, 35, 0x91a6bf, 0.55));
    }
    this.spawnRoadObject();
  }

  private drawRoom() {
    const { width, height } = this.scale;
    this.roomObjects.forEach(item => item.destroy());
    this.roomObjects = [];
    const addRoomObject = <T extends Phaser.GameObjects.GameObject,>(item: T): T => {
      this.roomObjects.push(item);
      return item;
    };
    addRoomObject(this.add.rectangle(width / 2, height * 0.56, width * 0.8, height * 0.68, 0x101c2a, 1))
      .setStrokeStyle(2, 0xffc777, 0.75);
    this.roomDoor = this.add.rectangle(width * 0.78, height * 0.48, 62, 116, 0x362b4c, 1)
      .setStrokeStyle(3, 0xffc777, 0.9).setName("room-door");
    addRoomObject(this.roomDoor);
    addRoomObject(this.add.circle(width * 0.78, height * 0.48, 5, 0xffe6a8));
    addRoomObject(this.add.rectangle(width * 0.34, height * 0.53, 78, 35, 0x243b52))
      .setStrokeStyle(2, 0x61dffc, 0.7);
    addRoomObject(this.add.text(width * 0.34, height * 0.53, "CLUE", {
      color: "#c5eaff", fontSize: "11px", fontStyle: "bold",
    }).setOrigin(0.5));
    addRoomObject(this.add.rectangle(width * 0.57, height * 0.72, 38, 26, 0x9471ff))
      .setStrokeStyle(2, 0xd4c4ff, 0.8).setName("room-switch");
    addRoomObject(this.add.text(width * 0.57, height * 0.72, "E", { color: "#fff", fontSize: "13px", fontStyle: "bold" })
      .setOrigin(0.5));
  }

  private drawBoss() {
    const { width, height } = this.scale;
    const boss = this.add.container(width / 2, height * 0.25).setDepth(2);
    boss.add([
      this.add.circle(0, 0, 50, 0x432859).setStrokeStyle(3, 0xff71c8, 0.9),
      this.add.circle(-17, -7, 7, 0x65eaff),
      this.add.circle(17, -7, 7, 0x65eaff),
      this.add.rectangle(0, 25, 38, 7, 0xff8acb),
    ]);
    boss.setName("boss");
    this.tweens.add({
      targets: boss,
      y: height * 0.29,
      duration: this.reducedMotion ? 1400 : 700,
      yoyo: true,
      repeat: -1,
      ease: "Sine.easeInOut",
    });
    this.add.text(width / 2, height * 0.42, "THE KNOWLEDGE WARDEN", {
      color: "#ff9ad7", fontSize: "12px", fontStyle: "bold", letterSpacing: 2,
    }).setOrigin(0.5);
    this.spawnBossAttack();
  }

  private drawQuizArena() {
    const { width, height } = this.scale;
    this.add.rectangle(width / 2, height / 2, width * 0.72, height * 0.82, 0x0b1625, 0.8)
      .setStrokeStyle(1, 0x51dfff, 0.3);
    for (let i = 0; i < 24; i++) {
      const star = this.add.circle(
        Phaser.Math.Between(30, width - 30),
        Phaser.Math.Between(50, height - 40),
        Phaser.Math.Between(1, 2),
        0x80eaff,
        Phaser.Math.FloatBetween(0.2, 0.75),
      );
      if (!this.reducedMotion) {
        this.tweens.add({ targets: star, alpha: 0.15, duration: Phaser.Math.Between(700, 1600), yoyo: true, repeat: -1 });
      }
    }
  }

  private spawnRoadObject() {
    const { width } = this.scale;
    const isBoost = Phaser.Math.Between(0, 4) === 0;
    const object = isBoost
      ? this.add.circle(Phaser.Math.Between(width * 0.23, width * 0.77), -24, 11, 0x58ecc4)
      : this.add.rectangle(Phaser.Math.Between(width * 0.24, width * 0.76), -36, 34, 30, 0xff728e);
    object.setData("kind", isBoost ? "boost" : "barrier");
    this.obstacles.push(object as unknown as Phaser.GameObjects.Rectangle);
    this.nextSpawn = this.time.now + Math.max(480, 1050 - this.level * 90);
  }

  private spawnTarget() {
    const { width } = this.scale;
    const target = this.add.circle(Phaser.Math.Between(width * 0.24, width * 0.76), 55, 17, 0x8c77ff)
      .setStrokeStyle(3, 0x62e8ff, 0.9).setDepth(3);
    this.targets.push(target);
    this.tweens.add({
      targets: target,
      x: Phaser.Math.Clamp(target.x + Phaser.Math.Between(-130, 130), 60, width - 60),
      duration: this.reducedMotion ? 1800 : 950,
      yoyo: true,
      repeat: -1,
      ease: "Sine.easeInOut",
    });
  }

  private spawnBossAttack() {
    if (this.mode !== "boss_battle") return;
    if (this.awaitingAnswer) {
      this.time.delayedCall(500, () => this.spawnBossAttack());
      return;
    }
    const { width, height } = this.scale;
    const phaseCount = this.bossHealth > 65 ? 1 : this.bossHealth > 30 ? 2 : 3;
    for (let index = 0; index < phaseCount; index++) {
      const spread = (index - (phaseCount - 1) / 2) * 70;
      const attack = this.add.circle(
        Phaser.Math.Clamp(this.player.x + spread, width * 0.22, width * 0.78),
        height * 0.39 - index * 18,
        9,
        phaseCount === 3 ? 0xff4fbd : 0xff76c8,
      ).setDepth(3).setData("kind", "attack");
      this.obstacles.push(attack as unknown as Phaser.GameObjects.Rectangle);
    }
    this.time.delayedCall(Math.max(1000, 1900 - this.level * 120), () => {
      if (this.awaitingAnswer) {
        this.time.delayedCall(500, () => this.spawnBossAttack());
      } else {
        this.spawnBossAttack();
      }
    });
  }

  private fireProjectile() {
    if (this.awaitingAnswer || this.mode === "escape_room") return;
    const color = this.mode === "boss_battle" ? 0x65ecff : 0xd8c9ff;
    const projectile = this.add.rectangle(this.player.x, this.player.y - 22, 7, 22, color).setDepth(5);
    projectile.setData("velocity", -480);
    this.projectiles.push(projectile);
    this.playTone(680, 0.05);
    if (this.mode === "boss_battle") {
      this.time.delayedCall(150, () => {
        if (!projectile.active) return;
        projectile.destroy();
        this.projectiles = this.projectiles.filter(item => item.active);
        this.triggerCheckpoint();
      });
    }
  }

  private handlePointer(x: number, y: number) {
    if (this.awaitingAnswer) return;
    if (this.mode === "escape_room") {
      const door = this.roomDoor;
      if (door && Phaser.Math.Distance.Between(x, y, door.x, door.y) < 120) this.triggerCheckpoint();
      else this.movePlayer(x, y);
      return;
    }
    if (this.mode === "boss_battle") {
      if (y < this.scale.height * 0.56) this.fireProjectile();
      else this.movePlayer(x, y);
      return;
    }
    if (this.mode === "quiz_challenge") {
      const target = this.targets.find(item => Phaser.Math.Distance.Between(x, y, item.x, item.y) < 40);
      if (target) {
        target.destroy();
        this.targets = this.targets.filter(item => item.active);
        this.triggerCheckpoint();
      } else {
        this.movePlayer(x, y);
        this.fireProjectile();
      }
      return;
    }
    this.movePlayer(x, y);
  }

  private movePlayer(x: number, y: number) {
    const { width, height } = this.scale;
    const margin = this.mode === "escape_room" ? 55 : width * 0.19;
    this.player.setPosition(
      Phaser.Math.Clamp(x, margin, width - margin),
      Phaser.Math.Clamp(y, height * 0.36, height * 0.86),
    );
  }

  update(_time: number, delta: number) {
    if (this.awaitingAnswer) return;
    const dt = Math.min(delta / 1000, 0.05);
    const direction = Number(this.cursors.right.isDown || this.keys.D.isDown)
      - Number(this.cursors.left.isDown || this.keys.A.isDown);
    const speed = this.mode === "car_racer"
      ? (this.cursors.up.isDown || this.keys.W.isDown ? 430 : 310) * (1 + this.level * 0.07)
      : 260;
    if (this.mode !== "escape_room") {
      this.player.x = Phaser.Math.Clamp(this.player.x + direction * 310 * dt, this.scale.width * 0.19, this.scale.width * 0.81);
    } else {
      const vertical = Number(this.cursors.down.isDown || this.keys.S.isDown)
        - Number(this.cursors.up.isDown || this.keys.W.isDown);
      this.player.x = Phaser.Math.Clamp(this.player.x + direction * 230 * dt, 45, this.scale.width - 45);
      this.player.y = Phaser.Math.Clamp(this.player.y + vertical * 230 * dt, this.scale.height * 0.37, this.scale.height * 0.82);
      if ((Phaser.Input.Keyboard.JustDown(this.keys.E) || Phaser.Input.Keyboard.JustDown(this.keys.SPACE)) && this.nearDoor()) {
        this.triggerCheckpoint();
      }
    }

    if (Phaser.Input.Keyboard.JustDown(this.keys.SPACE) && this.mode !== "escape_room") this.fireProjectile();

    if (this.mode === "car_racer") {
      this.distance += speed * dt;
      this.roadMarks.forEach(mark => {
        mark.y += speed * dt * 0.65;
        if (mark.y > this.scale.height + 35) mark.y = -35;
      });
      this.obstacles.forEach(object => { object.y += speed * dt; });
      this.projectiles.forEach(item => { item.y += Number(item.getData("velocity")) * dt; });
      this.collectRoadCollisions();
      if (this.time.now > this.nextSpawn) this.spawnRoadObject();
      if (this.distance - this.checkpointDistance >= 900) this.triggerCheckpoint();
    } else if (this.mode === "quiz_challenge") {
      this.targets.forEach(target => { target.y += (26 + this.level * 5) * dt; });
      this.projectiles.forEach(item => { item.y += Number(item.getData("velocity")) * dt; });
      this.collectQuizCollisions();
      if (!this.targets.length && !this.awaitingAnswer) this.spawnTarget();
      if (Phaser.Input.Keyboard.JustDown(this.keys.SPACE) && this.time.now > this.nextSpawn) this.spawnTarget();
    } else if (this.mode === "boss_battle") {
      this.obstacles.forEach(item => { item.y += (125 + this.level * 18) * dt; });
      this.projectiles.forEach(item => { item.y += Number(item.getData("velocity")) * dt; });
      this.collectBossCollisions();
    } else {
      const door = this.roomDoor;
      if (door && Phaser.Geom.Intersects.RectangleToRectangle(this.player.getBounds(), door.getBounds())) this.triggerCheckpoint();
    }

    this.obstacles = this.obstacles.filter(item => {
      if (!item.active || item.y > this.scale.height + 50) {
        item.destroy();
        return false;
      }
      return true;
    });
    this.projectiles = this.projectiles.filter(item => {
      if (!item.active || item.y < -40) {
        item.destroy();
        return false;
      }
      return true;
    });
    this.targets = this.targets.filter(item => {
      if (!item.active || item.y > this.scale.height + 30) {
        item.destroy();
        return false;
      }
      return true;
    });
    this.updateHud();
  }

  private collectRoadCollisions() {
    this.obstacles.forEach(object => {
      if (!object.active || !Phaser.Geom.Intersects.RectangleToRectangle(this.player.getBounds(), object.getBounds())) return;
      if (object.getData("kind") === "boost") {
        this.distance += 220;
        this.cameras.main.flash(100, 54, 255, 215);
        this.playTone(880, 0.08);
      } else {
        this.lives = Math.max(0, this.lives - 1);
        this.cameras.main.shake(this.reducedMotion ? 0 : 120, 0.003);
        this.playTone(170, 0.12);
      }
      object.destroy();
    });
  }

  private collectQuizCollisions() {
    this.projectiles.forEach(projectile => this.targets.forEach(target => {
      if (!projectile.active || !target.active) return;
      if (Phaser.Geom.Intersects.RectangleToRectangle(projectile.getBounds(), target.getBounds())) {
        projectile.destroy();
        target.destroy();
        this.targets = this.targets.filter(item => item.active);
        this.triggerCheckpoint();
      }
    }));
  }

  private collectBossCollisions() {
    this.obstacles.forEach(attack => {
      if (attack.active && Phaser.Geom.Intersects.RectangleToRectangle(this.player.getBounds(), attack.getBounds())) {
        attack.destroy();
        this.lives = Math.max(0, this.lives - 1);
        this.cameras.main.shake(this.reducedMotion ? 0 : 140, 0.004);
      }
    });
    this.projectiles.forEach(projectile => {
      if (projectile.active && projectile.y < this.scale.height * 0.48) {
        projectile.destroy();
        this.triggerCheckpoint();
      }
    });
  }

  private nearDoor() {
    const door = this.roomDoor;
    return Boolean(door && Phaser.Math.Distance.Between(this.player.x, this.player.y, door.x, door.y) < 115);
  }

  private triggerCheckpoint() {
    if (this.awaitingAnswer) return;
    this.awaitingAnswer = true;
    this.checkpointCount += 1;
    this.game.events.emit("arcade-checkpoint", this.snapshot());
    this.playTone(420, 0.07);
  }

  private snapshot(): ArcadeState {
    return {
      checkpoint_count: this.checkpointCount,
      player_x: this.player.x,
      player_y: this.player.y,
      distance: this.distance,
      room_index: this.roomTheme,
      lives: this.lives,
      boss_health: this.bossHealth,
      combo: this.combo,
      checkpoint_ready: this.awaitingAnswer,
    };
  }

  resolveAnswer(correct: boolean) {
    this.burst(correct ? 0x65eaff : 0xff728e);
    if (this.mode === "car_racer") {
      if (correct) {
        this.distance += 260;
        this.cameras.main.flash(this.reducedMotion ? 0 : 120, 50, 220, 255);
      } else {
        this.distance = Math.max(this.checkpointDistance, this.distance - 180);
        this.lives = Math.max(0, this.lives - 1);
        this.cameras.main.shake(this.reducedMotion ? 0 : 120, 0.002);
      }
    } else if (this.mode === "escape_room") {
      if (correct) {
        this.roomTheme += 1;
        this.drawRoom();
        this.player.setPosition(this.scale.width * 0.2, this.scale.height * 0.66);
      } else {
        this.lives = Math.max(0, this.lives - 1);
      }
    } else if (this.mode === "boss_battle") {
      if (correct) {
        const damage = this.bossDamage;
        this.bossHealth = Math.max(0, this.bossHealth - damage);
        this.combo += 1;
        const damageText = this.add.text(this.scale.width / 2, this.scale.height * 0.23, `-${damage}`, {
          color: "#76efff", fontSize: "24px", fontStyle: "bold",
        }).setOrigin(0.5).setDepth(9);
        this.tweens.add({
          targets: damageText,
          y: damageText.y - 42,
          alpha: 0,
          duration: this.reducedMotion ? 250 : 700,
          onComplete: () => damageText.destroy(),
        });
        this.cameras.main.flash(this.reducedMotion ? 0 : 140, 255, 100, 208);
      } else {
        this.combo = 0;
        this.lives = Math.max(0, this.lives - 1);
      }
    } else if (correct) {
      this.combo += 1;
      this.cameras.main.flash(this.reducedMotion ? 0 : 110, 93, 229, 255);
    } else {
      this.combo = 0;
      this.lives = Math.max(0, this.lives - 1);
    }
    this.updateHud();
  }

  private burst(color: number) {
    if (this.reducedMotion) return;
    for (let index = 0; index < 10; index++) {
      const particle = this.add.circle(this.player.x, this.player.y, Phaser.Math.Between(2, 4), color, 0.9).setDepth(8);
      const angle = Phaser.Math.FloatBetween(0, Math.PI * 2);
      const distance = Phaser.Math.Between(24, 76);
      this.tweens.add({
        targets: particle,
        x: particle.x + Math.cos(angle) * distance,
        y: particle.y + Math.sin(angle) * distance,
        alpha: 0,
        scale: 0.2,
        duration: Phaser.Math.Between(300, 600),
        onComplete: () => particle.destroy(),
      });
    }
  }

  resumeAfterAnswer() {
    if (!this.awaitingAnswer) return;
    this.awaitingAnswer = false;
    if (this.mode === "car_racer") this.checkpointDistance = this.distance;
    if (this.mode === "quiz_challenge") this.spawnTarget();
    this.updateHud();
  }

  setAudio(soundEnabled: boolean, musicEnabled: boolean) {
    this.soundEnabled = soundEnabled;
    this.musicEnabled = musicEnabled;
    this.musicEvent?.remove();
    if (musicEnabled) {
      this.musicEvent = this.time.addEvent({
        delay: 1500,
        loop: true,
        callback: () => this.playTone(110 + this.level * 10, 0.16, 0.015),
      });
    }
  }

  private playTone(frequency: number, duration: number, volume = 0.04) {
    if (!this.soundEnabled) return;
    if (!("context" in this.sound)) return;
    const context = this.sound.context;
    if (!context || !("createOscillator" in context)) return;
    if (context.state === "suspended") void context.resume();
    const oscillator = context.createOscillator();
    const gain = context.createGain();
    oscillator.frequency.value = frequency;
    gain.gain.value = volume;
    oscillator.connect(gain);
    gain.connect(context.destination);
    oscillator.start();
    oscillator.stop(context.currentTime + duration);
  }

  private updateHud() {
    const labels: Record<GameMode, string> = {
      quiz_challenge: "TARGETS",
      car_racer: "RACE DISTANCE",
      escape_room: "ROOMS",
      boss_battle: "BOSS VITALS",
    };
    const progress = this.mode === "car_racer"
      ? `${Math.floor(this.distance / 900)} checkpoints`
      : this.mode === "escape_room"
        ? `Room ${this.roomTheme + 1}`
        : this.mode === "boss_battle"
          ? `${this.bossHealth}% · ${this.lives} shields`
          : `Combo ×${this.combo}`;
    this.hud.setText(`${labels[this.mode]}   ${progress}   ♥ ${this.lives}   LEVEL ${this.level}`);
  }
}

export default function ArcadePhaser({
  mode,
  level,
  questionCount,
  outcome,
  continueToken,
  soundEnabled,
  musicEnabled,
  initialState,
  onCheckpoint,
}: Props) {
  const mountRef = useRef<HTMLDivElement>(null);
  const sceneRef = useRef<ArcadeScene | null>(null);
  const checkpointRef = useRef(onCheckpoint);
  const continueRef = useRef(continueToken);

  useEffect(() => { checkpointRef.current = onCheckpoint; }, [onCheckpoint]);
  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return;
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const scene = new ArcadeScene(mode, level, questionCount, reducedMotion, initialState);
    const game = new Phaser.Game({
      type: Phaser.AUTO,
      parent: mount,
      width: 900,
      height: 360,
      backgroundColor: "#070b13",
      scale: { mode: Phaser.Scale.RESIZE, autoCenter: Phaser.Scale.CENTER_BOTH },
      render: { antialias: true, pixelArt: false },
      fps: { target: reducedMotion ? 30 : 60 },
      scene: [scene],
    });
    const handleCheckpoint = (state: ArcadeState) => checkpointRef.current(state);
    game.events.on("arcade-checkpoint", handleCheckpoint);
    sceneRef.current = scene;
    scene.setAudio(soundEnabled, musicEnabled);
    return () => {
      game.events.off("arcade-checkpoint", handleCheckpoint);
      game.destroy(true);
      sceneRef.current = null;
    };
  }, [mode, level, questionCount]);

  useEffect(() => {
    if (outcome) sceneRef.current?.resolveAnswer(outcome.correct);
  }, [outcome]);

  useEffect(() => {
    if (continueToken !== continueRef.current) {
      continueRef.current = continueToken;
      sceneRef.current?.resumeAfterAnswer();
    }
  }, [continueToken]);

  useEffect(() => {
    sceneRef.current?.setAudio(soundEnabled, musicEnabled);
  }, [soundEnabled, musicEnabled]);

  return <div className={`phaser-arcade phaser-${mode}`} ref={mountRef} aria-label={`${mode.replaceAll("_", " ")} gameplay canvas`} />;
}
