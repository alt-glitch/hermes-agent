// statechart view for the desktop_lifecycle specs, told apart by their variables:
//   AppQuit{Old,New}: `phase` (quit flags and process exit), the ensure client and the renderer;
//   AppInstance{Old,New}: `link` (who Chromium's SingletonLock names) and each launch's place.
const name = (action) => action.replace(/\(.*$/s, "");
const isQuit = (v) => v.phase !== undefined;

// ---- AppQuit -------------------------------------------------------------------------------
const app = (v) => {
  if (v.phase === "quit") return "Quit: the app process is gone";
  if (v.phase === "quitting") return "Quitting: teardown runs, quit held";
  if (v.torn) return v.prompt ? "Asking again, the teardown already ran" : "Running, every backend start refused";
  return v.prompt ? "Asking: keep running or quit" : "Running";
};

const child = (v) => {
  if (v.ens === "none") return "No ensure client";
  if (v.ens === "exited") return "Ensure client exited";
  const who = v.reg ? "registered ensure client" : "untracked ensure client";
  return v.gw === "ready" ? `${who} running, gateway up` : `${who} starting the gateway`;
};

const renderer = (v) => (v.work > 0 ? "A turn is reported" : "No turn reported");

const SSH = { none: "No SSH backend", up: "SSH backend up", closed: "SSH backend closed" };

const quitStep = (action, from, to) => {
  switch (name(action)) {
    case "DialSpawnsEnsure":
      return "a dial spawns `hermes gateway ensure`";
    case "EnsureStartsGateway":
      return to.phase === "quit" ? "the orphaned client starts the gateway" : "the client starts the gateway";
    case "EnsureAnswers":
      return "the client answers and exits";
    case "SshConnects":
      return "an SSH backend connects";
    case "QuitClosesSsh":
      return "quit closes the SSH backend";
    case "RendererReportsWork":
      return to.work > 0 ? "a renderer reports a live turn" : "the turn ends";
    case "UserQuits":
      if (to.prompt) return "you quit, a turn is live: the app asks";
      return to.phase === "quit" ? "you quit, nothing to wait for: the app exits" : "you quit: teardown starts";
    case "UserKeepsRunning":
      return "you choose Keep Running";
    case "UserQuitsAnyway":
      return to.phase === "quit" ? "you choose Quit Anyway: the app exits" : "you choose Quit Anyway: teardown starts";
    case "TeardownEndsQuitReenters":
      return to.prompt ? "SSH teardown ends, quit re-enters and asks" : "SSH teardown ends, quit re-enters: the app exits";
    case "QuitStopsEnsure":
      return "quit stops the registered client";
    case "AppExits":
      return "the registry is empty: the app exits";
    default:
      return null;
  }
};

const quitGroup = (v) => (v.phase === "running" && !v.torn ? "running" : v.phase === "quit" ? "gone" : "quitting");

// ---- AppInstance ---------------------------------------------------------------------------
const LAUNCH = {
  start: "launching",
  locked: "holds the instance FileLock",
  secondary: "second launch: hands its argv over, exits",
  lost: "refused: owner answers kill(pid, 0)",
  read: "refused: owner answers kill(pid, 0)",
  stale: "judged the owner a zombie",
  unlinked: "removed SingletonLock",
  primary: "primary: owns the user data dir",
  exited: "exited as a second launch",
  crashed: "crashed into a zombie",
};
const LINK = { none: "no SingletonLock", Z: "SingletonLock names a zombie", A: "SingletonLock names A", B: "SingletonLock names B" };

const instanceState = (v) => ({ "Launch A": LAUNCH[v.pc.A], "Launch B": LAUNCH[v.pc.B], Lock: LINK[v.link] });

const moved = (from, to) => (from.pc.A !== to.pc.A ? "A" : "B");
const instanceStep = (action, from, to) => {
  const l = moved(from, to);
  switch (name(action)) {
    case "TakeInstanceLock":
      return to.pc[l] === "locked" ? `${l} takes the FileLock` : `${l} finds the FileLock held`;
    case "ChromiumRequest":
      return to.pc[l] === "primary" ? `${l} creates SingletonLock` : `${l} is refused the lock`;
    case "ReadLock":
      return to.pc[l] === "read" ? `${l} reads the lock's owner` : `${l} finds no lock, exits`;
    case "CheckOwner":
      return to.pc[l] === "stale" ? `${l} sees state Z: stale` : `${l} sees a live owner, exits`;
    case "UnlinkLock":
      return `${l} unlinks SingletonLock`;
    case "ChromiumRetry":
      return to.pc[l] === "primary" ? `${l} retries and creates SingletonLock` : `${l} retries, refused`;
    case "PrimaryCrashes":
      return `${l} crashes, unreaped`;
    default:
      return null;
  }
};

export const title = "Desktop app lifecycle: quit and its children, one instance per user data dir";

export const state = (v) =>
  isQuit(v) ? { App: app(v), "Ensure client": child(v), SSH: SSH[v.ssh], Renderer: renderer(v) } : instanceState(v);

const owners = (v) => ["A", "B"].filter((l) => v.pc[l] === "primary").length;
const instanceGroup = (v) => ["no owner", "one owner", "two owners"][owners(v)];

export const group = (v) => (isQuit(v) ? quitGroup(v) : instanceGroup(v));

export const colors = { running: "blue", quitting: "orange", gone: "tan", "no owner": "yellow", "one owner": "teal", "two owners": "pink" };

export const step = (action, from, to) => (isQuit(from) ? quitStep(action, from, to) : instanceStep(action, from, to));
