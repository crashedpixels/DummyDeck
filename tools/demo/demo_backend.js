// In-page stand-in for the DummyDeck server, used only by the published demo of Config Studio.
// The real page (desktop/static/index.html) talks to window.DD_DEMO instead of HTTP/WebSocket.
// __INTEGRATIONS__ and __PROFILES__ are filled in by tools/demo/build_demo.py from the real code.
(function () {
  const integrations = __INTEGRATIONS__;
  let profiles = __PROFILES__;
  const images = __IMAGES__; // id -> data URL (the real server stores files)
  let gameRules = [{ game: "Portal", start: { page: profiles[0].id }, stop: { back: true } }];
  let triggers = [];
  const cycleAt = {}; // "page/button" -> next step
  const clone = (x) => JSON.parse(JSON.stringify(x));
  const sim = {
    scene: "Main", muted: { "Mic/Aux": false, "Desktop Audio": false }, stream: false, record: false,
    sources: { "Main/Webcam": true, "Main/Chat Box": true },
    expressions: { Angry: false, Shocked: false, SmugWink: false }, discord: { mute: false, deaf: false }, live: true,
  };
  const OPTIONS = {
    obs: { scenes: ["Main", "BRB", "Camera Only", "Starting Soon"], inputs: ["Mic/Aux", "Desktop Audio"], sources: ["Webcam", "Chat Box", "Alerts"], media: ["Alerts"], texts: ["Chat Box"], filtered: ["Webcam"], filters: ["Blur"] },
    vts: { hotkeys: ["Wave", "Blush", "Spin"], expressions: ["Smile.exp3.json", "Angry.exp3.json"], models: ["CrashDummyVillain"], items: ["b_woozy.png"], effects: ["Raid"] }, music: { sounds: ["airhorn.wav"], apps: ["Running game", "Discord", "Spotify"] },
    dummytuber: { expressions: ["Angry", "Shocked", "SmugWink"], reactions: ["bonk", "nod", "shake", "wave", "laugh", "spin_eyes"], motions: ["tour", "sway", "look", "talk", "stop"], backgrounds: ["color", "green", "magenta", "checker"],
      rules: ["Raid!", "Big cheer"], params: ["ParamAngleX", "ParamMouthForm"], lighting: ["Studio"] },
    dummylauncher: { games: ["Portal"] }, steam: { games: ["Hades"] }, nanoleaf: { lights: ["Shapes"], effects: ["Northern Lights"] }, govee: { lights: ["H6076 1A2B"] }, lifx: { lights: ["Lamp"] }, pc: { devices: ["Headset"] },
    homeassistant: { switchable: ["light.studio", "switch.fan"], lights: ["light.studio"], runnable: ["scene.streaming", "script.raid"] },
    keylight: { lights: ["Key Light Left", "Key Light Right"] }, wled: { lights: ["Desk strip"], presets: ["Raid", "Calm"] },
    goxlr: { profiles: ["Default", "Gaming", "Podcast"], mic_profiles: ["SM7B", "Broadcast"] },
    goxlr_app: { profiles: ["Default", "Gaming"] },
    streamerbot: { actions: ["Hype Train", "Sound: Airhorn", "First Chatter"] },
  };
  let listener = () => {};
  const push = (m) => setTimeout(() => listener(clone(m)), 0);

  function stateOf(a) {
    const conn = (n) => (integrations.find((i) => i.name === n) || {}).status === "connected";
    if (!conn(a.type)) return null;
    if (a.type === "obs") {
      if (a.op === "scene") return sim.scene === a.scene;
      if (a.op === "mute") return !!sim.muted[a.input];
      if (a.op === "source") return sim.sources[`${a.scene}/${a.source}`] ?? null;
      if (a.op === "stream") return sim.stream;
      if (a.op === "record") return sim.record;
    }
    if (a.type === "dummytuber" && a.op === "expression") return !!sim.expressions[a.name];
    if (a.type === "discord" && a.op === "mute") return sim.discord.mute;
    if (a.type === "discord" && a.op === "deafen") return sim.discord.deaf;
    if (a.type === "twitch" && a.op === "live") return sim.live;
    return null;
  }
  function states() {
    const out = {};
    for (const p of profiles) for (const b of p.buttons) { const s = stateOf(b.action); if (s !== null) out[`${p.id}/${b.id}`] = s; }
    return out;
  }
  let last = {};
  function pushStates() {
    const now = states(), diff = {};
    for (const k of new Set([...Object.keys(now), ...Object.keys(last)])) if (now[k] !== last[k]) diff[k] = k in now ? now[k] : null;
    last = now;
    if (Object.keys(diff).length) push({ type: "button_states", states: diff });
  }
  const flip = (cur, mode) => (mode === "on" ? true : mode === "off" ? false : !cur);

  function run(a) {
    const integ = integrations.find((i) => i.name === a.type);
    if (integ) {
      if (!integ.enabled) return { ok: false, message: `${integ.title} is turned off in DummyDeck's Integrations` };
      if (integ.status !== "connected") return { ok: false, message: `${integ.title} is not connected (${integ.status_message || integ.status})` };
    }
    switch (a.type) {
      case "obs":
        if (a.op === "scene") { sim.scene = a.scene; return { ok: true, message: `Scene: ${a.scene}` }; }
        if (a.op === "mute") { sim.muted[a.input] = flip(sim.muted[a.input], a.mode); return { ok: true, message: `${a.input} ${sim.muted[a.input] ? "muted" : "unmuted"}` }; }
        if (a.op === "source") { const k = `${a.scene}/${a.source}`; sim.sources[k] = flip(sim.sources[k], a.mode); return { ok: true, message: `${a.source} ${sim.sources[k] ? "shown" : "hidden"}` }; }
        if (a.op === "stream") { sim.stream = flip(sim.stream, a.mode); return { ok: true, message: `Stream ${sim.stream ? "started" : "stopped"}` }; }
        if (a.op === "record") { sim.record = flip(sim.record, a.mode); return { ok: true, message: `Recording ${sim.record ? "started" : "stopped"}` }; }
        return { ok: true, message: `OBS: ${a.op}` };
      case "dummytuber":
        if (a.op === "expression") { const on = flip(sim.expressions[a.name], a.mode); for (const k in sim.expressions) sim.expressions[k] = false; sim.expressions[a.name] = on; return { ok: true, message: `${a.name} ${on ? "on" : "off"}` }; }
        if (a.op === "clear_expressions") { for (const k in sim.expressions) sim.expressions[k] = false; return { ok: true, message: "Expressions cleared" }; }
        if (a.op === "snapshot") return { ok: false, message: "The demo has no avatar to take a picture of" };
        return { ok: true, message: `DummyTuber: ${a.op} ${a.name || a.mode || ""}`.trim() };
      case "discord":
        if (a.op === "mute") { sim.discord.mute = flip(sim.discord.mute, a.mode); return { ok: true, message: sim.discord.mute ? "Muted" : "Unmuted" }; }
        if (a.op === "deafen") { sim.discord.deaf = flip(sim.discord.deaf, a.mode); return { ok: true, message: sim.discord.deaf ? "Deafened" : "Undeafened" }; }
        return { ok: true, message: `Discord: ${a.op}` };
      case "twitch":
        if (a.op === "clip") return { ok: true, message: "Clip created (demo)" };
        if (a.op === "live") return { ok: true, message: sim.live ? "Live" : "Offline" };
        return { ok: true, message: `Twitch: ${a.op}` };
      case "page": return { ok: true, message: a.to ? `${{ next: "Next page", prev: "Previous page", back: "Back", home: "First page" }[a.to]} (switches the phone that presses it)` : `Switched to page '${a.value}'` };
      case "folder": return { ok: true, message: "Opens the folder on the phone that presses it" };
      case "cycle": return run(((a.steps || [])[0] || {}).action || {});
      case "multi": { for (const s of a.steps || []) run(s); return { ok: true, message: `Ran ${(a.steps || []).length} steps` }; }
      case "none": return { ok: false, message: "Choose an action for this pad" };
      case "music": case "homeassistant": case "timer": case "warudo": case "pulsoid": case "hyperate": case "hue": case "keylight": case "wled": case "nanoleaf": case "govee": case "lifx": case "steam": case "pc": return { ok: true, message: "Done (demo)" };
      case "url": return { ok: true, message: `Opened ${a.value} (demo)` };
      default: return { ok: true, message: `${a.type}: ${a.op || ""} (demo)` };
    }
  }

  async function api(method, path, body) {
    await new Promise((r) => setTimeout(r, 120));
    if (path === "/api/profiles" && method === "GET") return { profiles: clone(profiles) };
    if (path === "/api/profiles" && method === "PUT") { profiles = clone(body.profiles); pushStates(); return { ok: true, profiles: clone(profiles) }; }
    if (path === "/api/pair" || path === "/api/backup") throw new Error("Not in this demo");
    if (path === "/api/button-states") { last = states(); return { states: clone(last) }; }
    if (path === "/api/test") {
      const r = run(body.action || {});
      // Testing a whole cycle pad steps it forward, like a press on the phone.
      const a = body.action || {};
      if (a.type === "cycle") {
        for (const pg of profiles) for (const b of pg.buttons) if (JSON.stringify(b.action) === JSON.stringify(a)) {
          const k = `${pg.id}/${b.id}`;
          const step = (cycleAt[k] || 0) % a.steps.length;
          Object.assign(r, run(a.steps[step].action || {}));
          cycleAt[k] = (step + 1) % a.steps.length;
          push({ type: "button_steps", steps: { [k]: cycleAt[k] } });
        }
      }
      pushStates(); return r;
    }
    if (path === "/api/images" && method === "POST") {
      const id = (Math.random().toString(16).slice(2) + "0000000000000000").slice(0, 16) + ".png";
      images[id] = "data:image/webp;base64," + body.data;
      return { ok: true, id };
    }
    if (path === "/api/game-rules") { if (method === "PUT") gameRules = clone(body.rules); return { rules: clone(gameRules) }; }
    if (path === "/api/triggers") { if (method === "PUT") triggers = clone(body.triggers); return { triggers: clone(triggers) }; }
    if (path === "/api/integrations") return { integrations: clone(integrations) };
    const m = path.match(/^\/api\/integrations\/([a-z_]+)(?:\/(\w+))?$/);
    if (m) {
      const integ = integrations.find((i) => i.name === m[1]);
      if (!integ) throw new Error("Unknown integration");
      if (!m[2] && method === "PUT") {
        integ.enabled = !!body.enabled;
        for (const [k, v] of Object.entries(body.settings || {})) if (k in integ.settings && v !== "••••••••") integ.settings[k] = v;
        integ.status = integ.enabled ? "connecting" : "disabled"; integ.status_message = "";
        if (integ.enabled) setTimeout(() => {
          const needsLogin = integ.has_login && !(integ.extra || {}).signed_in_as;
          integ.status = needsLogin ? "needs setup" : "connected";
          integ.status_message = needsLogin ? "Press Sign in" : "";
          push({ type: "integrations", integrations: clone(integrations) }); pushStates();
        }, 900);
        push({ type: "integrations", integrations: clone(integrations) }); pushStates();
        return clone(integ);
      }
      if (m[2] === "options") return { options: OPTIONS[integ.name] || {} };
      if (m[2] === "login") {
        if (integ.name === "twitch") {
          integ.extra = { user_code: "WDJB-MJHT", verification_uri: "https://www.twitch.tv/activate" };
          integ.status = "waiting"; integ.status_message = "";
          setTimeout(() => { integ.extra = { signed_in_as: "crashdummy" }; integ.status = "connected"; integ.status_message = "Signed in as crashdummy"; push({ type: "integrations", integrations: clone(integrations) }); pushStates(); }, 6000);
        } else {
          integ.extra = { signed_in_as: "crashdummy" }; integ.status = "connected"; integ.status_message = "Signed in as crashdummy";
        }
        push({ type: "integrations", integrations: clone(integrations) }); pushStates();
        return { ok: true };
      }
      if (m[2] === "logout") { integ.extra = {}; integ.status = "needs setup"; integ.status_message = "Press Sign in"; push({ type: "integrations", integrations: clone(integrations) }); pushStates(); return { ok: true }; }
    }
    throw new Error("Not available in the demo");
  }

  window.DD_DEMO = {
    info: () => ({ server_name: "Studio-PC", server_version: "1.6.0", port: 8790, lan_ips: ["192.168.1.42"], is_local: true, pin: "482910",
                   connected_clients: [{ device_name: "Pixel 8", remote: "192.168.1.57" }] }),
    api,
    subscribe(fn) {
      listener = fn; last = states();
      const steps = {};
      for (const pg of profiles) for (const b of pg.buttons) if (b.action.type === "cycle") steps[`${pg.id}/${b.id}`] = 0;
      push({ type: "button_steps", steps });
    },
    imageUrl: (id) => images[id] || "",
    // The browser deck's connection: the same messages the real server sends a phone.
    deck(onMessage) {
      const tops = () => profiles.filter((p) => !p.folder);
      const me = { active: tops()[0].id, stack: [] };
      const out = (m) => setTimeout(() => onMessage(clone(m)), 0);
      const page = () => out({ type: "set_profile", profile_id: me.active, can_go_back: me.stack.length > 0 });
      const stepsNow = () => { const s = {}; for (const pg of profiles) for (const b of pg.buttons) if (b.action.type === "cycle") s[`${pg.id}/${b.id}`] = (cycleAt[`${pg.id}/${b.id}`] || 0) % b.action.steps.length; return s; };
      const prev = listener;
      listener = (m) => { prev(m); if (m.type === "button_states" || m.type === "button_steps") onMessage(m); };
      return {
        send(m) {
          if (m.type === "auth") {
            if (m.active_profile_id && profiles.some((p) => p.id === m.active_profile_id)) me.active = m.active_profile_id;
            out({ type: "auth_ok", server_name: "Studio-PC", profiles, active_profile_id: me.active });
            out({ type: "button_states", states: states() });
            out({ type: "button_steps", steps: stepsNow() });
          } else if (m.type === "set_profile") { me.active = m.profile_id; me.stack = []; }
          else if (m.type === "back") {
            if (me.stack.length) me.active = me.stack.pop(); else if ((profiles.find((p) => p.id === me.active) || {}).folder) me.active = tops()[0].id;
            page();
          } else if (m.type === "press") {
            const pg = profiles.find((p) => p.id === m.profile_id);
            const b = pg && pg.buttons.find((x) => x.id === m.button_id);
            if (!b) return;
            let a = b.action, r;
            if (a.type === "cycle") {
              const k = `${pg.id}/${b.id}`, i = (cycleAt[k] || 0) % a.steps.length;
              a = a.steps[i].action; r = run(a);
              if (r.ok) { cycleAt[k] = (i + 1) % b.action.steps.length; push({ type: "button_steps", steps: { [k]: cycleAt[k] } }); }
            } else r = run(a);
            if (r.ok && a.type === "folder") { me.stack.push(me.active); me.active = a.value; page(); r.message = "Opened folder"; }
            else if (r.ok && a.type === "page") {
              const t = tops(), base = me.stack[0] || me.active, i = Math.max(0, t.findIndex((p) => p.id === base));
              if (a.to === "back") { if (me.stack.length) me.active = me.stack.pop(); else if ((profiles.find((p) => p.id === me.active) || {}).folder) me.active = t[0].id; }
              else if (a.to === "next") { me.active = t[(i + 1) % t.length].id; me.stack = []; }
              else if (a.to === "prev") { me.active = t[(i - 1 + t.length) % t.length].id; me.stack = []; }
              else if (a.to === "home") { me.active = t[0].id; me.stack = []; }
              else { me.active = a.value; me.stack = []; }
              page(); r.message = r.message.replace(/ \(switches.*\)$/, "");
            }
            out({ type: "action_result", button_id: b.id, ok: r.ok, message: r.message });
            pushStates();
          }
        },
      };
    },
  };
})();
