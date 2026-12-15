import 'package:flutter/material.dart';

import 'api.dart';
import 'screens/approvals_screen.dart';
import 'screens/avatar_screen.dart';
import 'screens/chat_screen.dart';
import 'screens/settings_screen.dart';
import 'screens/status_screen.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const NymraxApp());
}

class NymraxApp extends StatelessWidget {
  const NymraxApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Nymrax',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(colorSchemeSeed: Colors.indigo, useMaterial3: true),
      darkTheme: ThemeData(
          colorSchemeSeed: Colors.indigo, brightness: Brightness.dark, useMaterial3: true),
      home: const Home(),
    );
  }
}

class Home extends StatefulWidget {
  const Home({super.key});

  @override
  State<Home> createState() => _HomeState();
}

class _HomeState extends State<Home> {
  static const _store = SettingsStore();

  ServerSettings? _settings;
  NymraxApi? _api;
  int _tab = 0;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _api?.close();
    super.dispose();
  }

  Future<void> _load() async {
    final s = await _store.load();
    if (!mounted) return;
    _apply(s);
    // First run: go straight to Settings.
    if (!s.isConfigured) setState(() => _tab = 4);
  }

  void _apply(ServerSettings s) {
    final old = _api;
    setState(() {
      _settings = s;
      _api = s.isConfigured ? NymraxApi(s) : null;
    });
    old?.close();
  }

  Future<void> _save(ServerSettings s) async {
    await _store.save(s);
    if (mounted) _apply(s);
  }

  @override
  Widget build(BuildContext context) {
    final settings = _settings;
    if (settings == null) {
      return const Scaffold(body: Center(child: CircularProgressIndicator()));
    }
    final api = _api;
    final pages = <Widget>[
      _needsServer(api, (a) => ChatScreen(api: a)),
      _needsServer(api, (a) => ApprovalsScreen(api: a)),
      _needsServer(api, (a) => StatusScreen(api: a)),
      _needsServer(api, (a) => AvatarScreen(api: a)),
      SettingsScreen(settings: settings, onSave: _save),
    ];
    return Scaffold(
      body: SafeArea(child: IndexedStack(index: _tab, children: pages)),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab,
        onDestinationSelected: (i) => setState(() => _tab = i),
        destinations: const [
          NavigationDestination(icon: Icon(Icons.chat_bubble_outline), label: 'Chat'),
          NavigationDestination(icon: Icon(Icons.fact_check_outlined), label: 'Approvals'),
          NavigationDestination(icon: Icon(Icons.monitor_heart_outlined), label: 'Status'),
          NavigationDestination(icon: Icon(Icons.face_outlined), label: 'Avatar'),
          NavigationDestination(icon: Icon(Icons.settings_outlined), label: 'Settings'),
        ],
      ),
    );
  }

  Widget _needsServer(NymraxApi? api, Widget Function(NymraxApi) build) {
    if (api == null) {
      return const Center(
          child: Padding(
              padding: EdgeInsets.all(24),
              child: Text('Add your server address in Settings first.', textAlign: TextAlign.center)));
    }
    // The key rebuilds the screen when the server settings change.
    return KeyedSubtree(key: ObjectKey(api), child: build(api));
  }
}
