module.exports = {
  version: "7.0",
  menu: async (kernel, info) => {
    if (info.running("install.json")) {
      return [{ default: true, icon: "fa-solid fa-plug", text: "Installing", href: "install.json" }]
    }
    if (info.running("start.json")) {
      return [{ default: true, icon: "fa-solid fa-terminal", text: "Running", href: "start.json" }]
    }
    const installed = info.exists((process.env.LOCALAPPDATA || "") + "\\Programs\\OpenCADStudio\\OpenCADStudio.exe")
    if (!installed) {
      return [{ default: true, icon: "fa-solid fa-plug", text: "Install", href: "install.json" }]
    }
    return [
      { default: true, icon: "fa-solid fa-power-off", text: "Start", href: "start.json" },
      { icon: "fa-solid fa-plug", text: "Install", href: "install.json" }
    ]
  }
}
