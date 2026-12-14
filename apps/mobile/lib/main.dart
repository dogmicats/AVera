import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:media_kit/media_kit.dart';
import 'core/api_client.dart';
import 'core/app_state.dart';
import 'core/storage.dart';
import 'pages/app_shell.dart';
import 'theme/avera_theme.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  // Initialize native libmpv media_kit runtime
  MediaKit.ensureInitialized();

  // Edge-to-edge obsidian portrait shell (player unlocks landscape on entry)
  SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
  SystemChrome.setSystemUIOverlayStyle(
    const SystemUiOverlayStyle(
      statusBarColor: Colors.transparent,
      statusBarIconBrightness: Brightness.light,
      systemNavigationBarColor: Colors.transparent,
      systemNavigationBarIconBrightness: Brightness.light,
    ),
  );
  SystemChrome.setPreferredOrientations(const [DeviceOrientation.portraitUp]);

  final storage = AveraStorage();
  final api = AveraApiClient();
  final theme = AveraThemeController();
  final appState = AveraAppState(storage: storage, api: api, theme: theme);
  appState.bootstrap();

  runApp(AveraRootApp(appState: appState));
}

class AveraRootApp extends StatelessWidget {
  const AveraRootApp({super.key, required this.appState});
  final AveraAppState appState;

  @override
  Widget build(BuildContext context) {
    return AveraAppScope(
      state: appState,
      child: AveraThemeScope(
        controller: appState.theme,
        child: ListenableBuilder(
          listenable: appState.theme,
          builder: (ctx, _) {
            return MaterialApp(
              title: 'AVera',
              debugShowCheckedModeBanner: false,
              theme: appState.theme.buildThemeData(),
              home: const AveraAppShell(showLaunchVeil: true),
            );
          },
        ),
      ),
    );
  }
}
