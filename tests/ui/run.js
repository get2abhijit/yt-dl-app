// Starts the fake-backend server, runs ui.test.js against it, then stops the server.
const { spawn } = require("child_process");
const path = require("path");
const py = process.env.PYTHON || "python";
const server = spawn(py, [path.join(__dirname, "serve_fake.py")], { stdio: "inherit" });
setTimeout(() => {
  const t = spawn(process.execPath, [path.join(__dirname, "ui.test.js")], { stdio: "inherit" });
  t.on("exit", (code) => { server.kill(); process.exit(code); });
}, 3500);
