import Flutter
import UIKit

@main
@objc class AppDelegate: FlutterAppDelegate, FlutterImplicitEngineDelegate {
  private var playbackChannel: FlutterMethodChannel?

  override func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
  ) -> Bool {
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
    channel.setMethodCallHandler { call, result in
      switch call.method {
      case "isScreenOff":
        result(!UIApplication.shared.isProtectedDataAvailable)
      case "isOnWifi":
        result(true)
      case "setAutoPip", "enterPip":
        result(false)
      default:
        result(FlutterMethodNotImplemented)
      }
    }
  }

  @objc private func handleScreenLock() {
    playbackChannel?.invokeMethod("onScreenOff", arguments: nil)
  }
}
