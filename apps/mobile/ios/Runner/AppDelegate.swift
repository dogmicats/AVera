import Flutter
import UIKit
import Network

@main
@objc class AppDelegate: FlutterAppDelegate, FlutterImplicitEngineDelegate {
  private let wifiMonitor = NWPathMonitor()
  private let wifiLock = NSLock()
  private var wifiAvailable = false
  private var playbackChannel: FlutterMethodChannel?
  private var storyExportChannel: FlutterMethodChannel?
  private var storyExportCoordinator: StoryHtmlExportCoordinator?

  override func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
  ) -> Bool {
    wifiMonitor.pathUpdateHandler = { [weak self] path in
      guard let self = self else { return }
      self.wifiLock.lock()
      self.wifiAvailable = path.status == .satisfied && path.usesInterfaceType(.wifi) && !path.isExpensive
      self.wifiLock.unlock()
    }
    wifiMonitor.start(queue: DispatchQueue(label: "io.github.dogmicats.avera.wifi"))
    NotificationCenter.default.addObserver(
      self,
      selector: #selector(handleScreenLock),
      name: UIApplication.protectedDataWillBecomeUnavailableNotification,
      object: nil
    )
    return super.application(application, didFinishLaunchingWithOptions: launchOptions)
  }

  func didInitializeImplicitFlutterEngine(_ engineBridge: FlutterImplicitEngineBridge) {
    GeneratedPluginRegistrant.register(with: engineBridge.pluginRegistry)
    let channel = FlutterMethodChannel(
      name: "io.github.dogmicats.avera/playback",
      binaryMessenger: engineBridge.applicationRegistrar.messenger()
    )
    playbackChannel = channel
    channel.setMethodCallHandler { [weak self] call, result in
      switch call.method {
      case "isScreenOff":
        result(!UIApplication.shared.isProtectedDataAvailable)
      case "isOnWifi":
        guard let self = self else { result(false); return }
        self.wifiLock.lock()
        let available = self.wifiAvailable
        self.wifiLock.unlock()
        result(available)
      case "isPipSupported":
        result(false)
      case "setAutoPip", "enterPip":
        result(false)
      default:
        result(FlutterMethodNotImplemented)
      }
    }
    let exportChannel = FlutterMethodChannel(
      name: "io.github.dogmicats.avera/story_export",
      binaryMessenger: engineBridge.applicationRegistrar.messenger()
    )
    storyExportChannel = exportChannel
    let coordinator = StoryHtmlExportCoordinator(windowProvider: { [weak self] in
      self?.window
    })
    storyExportCoordinator = coordinator
    exportChannel.setMethodCallHandler { [weak coordinator] call, result in
      guard call.method == "saveHtmlFile" else {
        result(FlutterMethodNotImplemented)
        return
      }
      guard let coordinator = coordinator else {
        result(FlutterError(code: "UNAVAILABLE", message: "导出通道不可用", details: nil))
        return
      }
      coordinator.handleSaveHtml(arguments: call.arguments, result: result)
    }
  }

  @objc private func handleScreenLock() {
    playbackChannel?.invokeMethod("onScreenOff", arguments: nil)
  }
}

private final class StoryHtmlExportCoordinator: NSObject,
  UIDocumentPickerDelegate,
  UIAdaptivePresentationControllerDelegate
{
  private let maxBytes = 12 * 1024 * 1024
  private let rootFolderName = "avera_story_export"
  private let windowProvider: () -> UIWindow?
  private var pendingResult: FlutterResult?
  private var activeTempDir: URL?

  init(windowProvider: @escaping () -> UIWindow?) {
    self.windowProvider = windowProvider
    super.init()
    // Remove only abandoned, private staging folders left by a terminated app.
    // Never traverse a link or touch a user's chosen export destination.
    let root = exportRootDir()
    let fm = FileManager.default
    guard (try? root.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink) == false,
          let files = try? fm.contentsOfDirectory(at: root,
            includingPropertiesForKeys: [.isDirectoryKey, .isSymbolicLinkKey]) else { return }
    for url in files where UUID(uuidString: url.lastPathComponent) != nil {
      guard let attrs = try? url.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey]),
            attrs.isDirectory == true, attrs.isSymbolicLink == false,
            isWithinDirectory(url, parent: root) else { continue }
      try? fm.removeItem(at: url)
    }
  }

  deinit {
    cleanupTempDir()
  }

  func handleSaveHtml(arguments: Any?, result: @escaping FlutterResult) {
    if !Thread.isMainThread {
      DispatchQueue.main.async { [weak self] in
        self?.handleSaveHtml(arguments: arguments, result: result)
      }
      return
    }
    if pendingResult != nil {
      result(FlutterError(code: "BUSY", message: "导出正在进行中", details: nil))
      return
    }
    guard let args = arguments as? [String: Any],
          let typedData = args["bytes"] as? FlutterStandardTypedData else {
      result(FlutterError(code: "INVALID_ARGS", message: "导出参数无效", details: nil))
      return
    }
    let data = typedData.data
    guard !data.isEmpty, data.count <= maxBytes else {
      result(FlutterError(code: "INVALID_ARGS", message: "导出文件大小无效", details: nil))
      return
    }
    let safeName = sanitizeFileName(args["fileName"] as? String)
    let rootDir = exportRootDir()
    let runDir = rootDir
      .appendingPathComponent(UUID().uuidString, isDirectory: true)
      .standardizedFileURL
    let fileURL = runDir
      .appendingPathComponent(safeName, isDirectory: false)
      .standardizedFileURL

    guard isWithinDirectory(runDir, parent: rootDir),
          isWithinDirectory(fileURL, parent: runDir),
          fileURL.deletingLastPathComponent().standardizedFileURL == runDir else {
      result(FlutterError(code: "INVALID_ARGS", message: "导出文件名无效", details: nil))
      return
    }

    do {
      try FileManager.default.createDirectory(at: runDir, withIntermediateDirectories: true)
      try data.write(to: fileURL, options: [.atomic, .completeFileProtection])
    } catch {
      try? FileManager.default.removeItem(at: runDir)
      result(FlutterError(code: "IO_ERROR", message: "准备导出文件失败", details: nil))
      return
    }

    guard let presenter = topViewController() else {
      try? FileManager.default.removeItem(at: runDir)
      result(FlutterError(code: "NO_VIEW_CONTROLLER", message: "当前页面无法打开文件保存器", details: nil))
      return
    }

    let picker: UIDocumentPickerViewController
    if #available(iOS 14.0, *) {
      picker = UIDocumentPickerViewController(forExporting: [fileURL], asCopy: true)
    } else {
      picker = UIDocumentPickerViewController(url: fileURL, in: .exportToService)
    }
    picker.delegate = self
    picker.presentationController?.delegate = self
    if #available(iOS 13.0, *) {
      picker.shouldShowFileExtensions = true
    }
    if let popover = picker.popoverPresentationController {
      popover.sourceView = presenter.view
      popover.sourceRect = CGRect(
        x: presenter.view.bounds.midX,
        y: presenter.view.bounds.midY,
        width: 1,
        height: 1
      )
      popover.permittedArrowDirections = []
    }

    pendingResult = result
    activeTempDir = runDir
    presenter.present(picker, animated: true, completion: nil)
  }

  func documentPicker(
    _ controller: UIDocumentPickerViewController,
    didPickDocumentsAt urls: [URL]
  ) {
    finish(with: "saved")
  }

  func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) {
    finish(with: "cancelled")
  }

  func presentationControllerDidDismiss(_ presentationController: UIPresentationController) {
    finish(with: "cancelled")
  }

  private func finish(with value: Any) {
    let callback = pendingResult
    pendingResult = nil
    cleanupTempDir()
    callback?(value)
  }

  private func exportRootDir() -> URL {
    FileManager.default.temporaryDirectory
      .appendingPathComponent(rootFolderName, isDirectory: true)
      .standardizedFileURL
  }

  private func isWithinDirectory(_ child: URL, parent: URL) -> Bool {
    let parentPath = parent.standardizedFileURL.path
    let prefix = parentPath.hasSuffix("/") ? parentPath : parentPath + "/"
    return child.standardizedFileURL.path.hasPrefix(prefix)
  }

  private func cleanupTempDir() {
    guard let dir = activeTempDir?.standardizedFileURL else { return }
    activeTempDir = nil
    let rootDir = exportRootDir()
    guard isWithinDirectory(dir, parent: rootDir) else { return }
    try? FileManager.default.removeItem(at: dir)
  }

  private func sanitizeFileName(_ raw: String?) -> String {
    let input = raw ?? ""
    let lastPart = input
      .replacingOccurrences(of: "\\", with: "/")
      .split(separator: "/")
      .last
      .map(String.init) ?? ""
    let forbidden = CharacterSet(charactersIn: "<>:\"/\\|?*")
      .union(.controlCharacters)
      .union(.newlines)
    let cleaned = lastPart.unicodeScalars.map { scalar -> String in
      forbidden.contains(scalar) ? "_" : String(scalar)
    }.joined().replacingOccurrences(of: "..", with: "_")
    let trimmed = cleaned
      .trimmingCharacters(in: .whitespacesAndNewlines)
      .trimmingCharacters(in: CharacterSet(charactersIn: "."))
    guard !trimmed.isEmpty, trimmed != ".", trimmed != ".." else {
      return "avera-story.html"
    }
    let ensured = trimmed.lowercased().hasSuffix(".html") ? trimmed : "\(trimmed).html"
    if ensured.count <= 96 {
      return ensured
    }
    let stem = String(ensured.prefix(91))
      .trimmingCharacters(in: .whitespacesAndNewlines)
      .trimmingCharacters(in: CharacterSet(charactersIn: "."))
    return stem.isEmpty ? "avera-story.html" : "\(stem).html"
  }

  private func topViewController() -> UIViewController? {
    var root: UIViewController?
    if #available(iOS 13.0, *) {
      let scenes = UIApplication.shared.connectedScenes
        .compactMap { $0 as? UIWindowScene }
      let activeScene = scenes.first { $0.activationState == .foregroundActive } ?? scenes.first
      let keyWindow = activeScene?.windows.first { $0.isKeyWindow } ?? activeScene?.windows.first
      root = keyWindow?.rootViewController
    }
    if root == nil {
      root = windowProvider()?.rootViewController
    }
    var current = root
    while let presented = current?.presentedViewController, !presented.isBeingDismissed {
      current = presented
    }
    return current
  }
}
