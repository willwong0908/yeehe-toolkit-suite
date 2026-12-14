// The pinned shell owns prompts, progress, IPC sender checks and task shutdown.
// Adapt the transport and settings bridge without changing the bundled DSH Host.
function replaceBlock(text, start, end, replacement) {
  const begin = text.indexOf(start), finish = text.indexOf(end, begin + start.length)
  if (begin < 0 || finish < 0 || text.indexOf(start, begin + 1) !== -1)
    throw Error('DSH 更新接口与固定版本不一致：' + start)
  return text.slice(0, begin) + replacement + text.slice(finish)
}

export function brandUpdatePreload(preload, version) {
  const hook = 'if (process.platform === "win32") installMandatoryUpdateOverlay();'
  if (preload.split(hook).length !== 2) throw Error('DSH 强制更新界面与固定版本不一致')
  preload = preload.replace(hook, '')
  return replaceBlock(preload, '\t\tupdates: {\n\t\t\tchannels: {',
    '\t\t\tstatus: () => electron.ipcRenderer.invoke(DESKTOP_IPC.updatesStatus)',
    '\t\tupdates: {\n\t\t\tyeeheVersion: ' + JSON.stringify(version) + ',\n')
}

export function brandUpdates(main, version, one) {
  main = one(main, 'import electronUpdater from "electron-updater";', 'import { YeeheUpdates, updateFetch } from "./yeehe-updates.mjs";')
  main = one(main, 'const { autoUpdater } = electronUpdater;', '')
  main = one(main, 'updater = autoUpdater, enabled = () => app.isPackaged && existsSync(join(process.resourcesPath, "app-update.yml"))',
    'updater, enabled = () => true')
  main = replaceBlock(main, '\t\tif (updater === autoUpdater) {', '\t\tthis.updater.autoDownload', '')
  main = replaceBlock(main, '\tconst manifest = JSON.parse(await readFile$1(join(app.getAppPath(), "package.json"), "utf8"));',
    '\tconst updates = new DesktopUpdateCoordinator', `	const packagedChannel = "stable";
	channelState = {channel: packagedChannel, packagedChannel, changing: false};
	const updateRoot = resolve(process.resourcesPath, "..", "..");
	const patchHelper = join(updateRoot, "app", "update", "assistant_patch.py");
	const patchPython = join(process.resourcesPath, "runtime", "primary-runtime", "dependencies", "python");
	const patchArgs = (action, file, hash, target) =>
		["-I", "-X", "utf8", patchHelper, action, updateRoot, file, hash, ${JSON.stringify(version)}, target];
	const startInstaller = async (exe, args, options) => {
		const child = spawn(exe, args, {detached: true, stdio: "ignore", ...options});
		await new Promise((resolve, reject) => { child.once("spawn", resolve); child.once("error", reject); });
		child.unref();
		app.quit();
	};
	const transport = new YeeheUpdates({
		version: ${JSON.stringify(version)}, directory: join(app.getPath("userData"), "yeehe-updates"),
		fetch: (url, options) => updateFetch(url, options, (u, o) => session.defaultSession.fetch(u, o)),
		patch: process.platform === "win32" && existsSync(patchHelper) &&
			existsSync(join(updateRoot, "译禾小助手.exe")) &&
			existsSync(join(patchPython, "pythonw.exe")) ? {
			check: (file, hash, target, signal) => new Promise((resolve, reject) => {
				execFile(join(patchPython, "python.exe"), patchArgs("check", file, hash, target),
					{signal, timeout: 45000, windowsHide: true}, error => error ? reject(error) : resolve());
			}),
			install: (file, hash, target) => startInstaller(join(patchPython, "pythonw.exe"),
				[...patchArgs("apply", file, hash, target), String(process.pid)], {windowsHide: true}),
			installChain: steps => startInstaller(join(patchPython, "pythonw.exe"),
				["-I", "-X", "utf8", join(updateRoot, "app", "term_extractor_app", "assistant_update_chain.py"),
				updateRoot, JSON.stringify(steps), String(process.pid)],
				{windowsHide: true})
		} : undefined,
		install: async installer => {
			const root = updateRoot;
			const args = [];
			if (existsSync(join(root, "译禾小助手.exe"))) {
				args.push("/S", "/UPDATE");
				if (!existsSync(join(process.resourcesPath, "yeehe-shortcuts.txt"))) args.push("/PORTABLE");
				// NSIS consumes the final /D= argument through the end of the command line.
				args.push("/D=" + root);
			}
			await startInstaller(installer, args, {windowsVerbatimArguments: true});
		}
	});
	await transport.initialize();
`)
  // This build ships one assistant channel. Do not read or mutate old DSH
  // nightly preferences, or honor a mandatory-policy origin from the vendor.
  main = replaceBlock(main, '\tif (typeof manifest !== "object" || manifest === null) throw new Error("desktop policy: invalid application manifest");',
    '\tautomaticCheck();\n\tawait reconcileBackend()', '')
  main = replaceBlock(main, '\t}, void 0, void 0, void 0, (success, reason) => {',
    '\tconst updateSchedule =', '\t}, transport, () => true, () => transport.version, undefined, packagedChannel);\n')
  main = one(main, '\t\tawait track("desktop_upgrade_install_restart_click", {});\n', '')
  main = one(main, '\t\ttrack("desktop_upgrade_click", {});\n', '')
  main = one(main, 'this.updater.quitAndInstall(true, true);', 'await this.updater.quitAndInstall();')
  main = one(main, 'return this.setState(this.failure(error, "install"));',
    'if (error.code === "YEEHE_INSTALLER_CHANGED") this.release = {kind:"checked", version};\n\t\t\t\treturn this.setState(this.failure(error, "install"));')
  main = one(main, 'if (state.phase === "ready" || state.phase === "error" && state.failedOperation === "install")',
    'if (state.phase === "ready" || state.phase === "error" && state.failedOperation === "install" && updates.downloaded)')
  main = one(main, 'if (state.phase !== "available" && !(state.phase === "error" && state.failedOperation === "download")) return;',
    'if (state.phase !== "available" && !(state.phase === "error" && ["download","install"].includes(state.failedOperation))) return;')
  main = one(main, 'this.updater.off("download-progress", this.onProgress);', 'this.cancellation?.cancel();\n\t\tthis.updater.off("download-progress", this.onProgress);')
  main = replaceBlock(main, '\tlet channelRequests = 0;', '\tipcMain.handle(DESKTOP_IPC.updatesStatus',
    '\tipcMain.handle(DESKTOP_IPC.updatesChannelSet, event => { assertProductSender(event); return {kind: "unchanged", state: channelState}; });\n')
  main = replaceBlock(main, '\tlet configurationPrompt;', '\tlet promptOperation;', '')
  main = one(main, '\t\tif (channelState?.error !== void 0) return showConfigurationError();', '')
  main = one(main, '\t\tawait openUpdatePrompt();', '\t\tawait openUpdatePrompt(true);')
  main = one(main, 'detail: formatDesktopMessage(locale.messages.updateCurrentDetail, { version: app.getVersion() })',
    'detail: formatDesktopMessage(locale.messages.updateCurrentDetail, { version: transport.version })')
  main = replaceBlock(main, '\t\t\t\tif (manual) {\n\t\t\t\t\tif ((await ordinaryMessageBox({', '\t\t\t\tif (!isMandatory() && state.version', `				const choice = await ordinaryMessageBox({
					title: "译禾小助手更新",
					message: formatDesktopMessage(locale.messages.updateAvailable, {version: state.version}),
					detail: transport.release?.notes || locale.messages.updateDetail,
					buttons: [locale.messages.updateDownload, "稍后提醒", "跳过此版本"],
					cancelId: 1
				});
				if (choice.response !== 0) {
					await transport.defer(state.version, choice.response === 2);
					publishUpdate(updates.state);
					return;
				}
`)
  main = one(main, '\t\tupdateState = state;', `		updateState = state;
		if (state.phase === "available" && enteredWorkspace && !quitting && mainWindow?.isVisible() &&
			!promptOperation && !updateDialog.isOpen && transport.shouldRemind(state.version)) {
			queueMicrotask(() => { if (!promptOperation && !quitting && updates.state === state) void openUpdatePrompt(); });
		}`)
  main = one(main, '\t\t...presentDesktopUpdate(state),', '\t\t...presentDesktopUpdate(state.phase === "available" && !transport.shouldRemind(state.version) ? {phase: "idle"} : state),')
  main = one(main, '\t\tenteredWorkspace = true;', '\t\tenteredWorkspace = true;\n\t\tpublishUpdate(updateState);')
  main = one(main, 'checkUpdatesMenu: "检查更新…"', 'checkUpdatesMenu: "检查译禾更新…"')
  main = main.replace(/(updateTitle:\s*"[^"\n]*)DeepSeek Harness/g, '$1译禾小助手')
  main = replaceBlock(main, '\t\t...process.platform === "darwin" || process.platform === "win32" ? [{\n\t\t\tlabel: currentDesktopLocale().messages.cliCommandMenu,',
    '\t\t{ type: "separator" },', '')
  return main
}
