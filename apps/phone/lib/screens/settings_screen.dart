import 'package:flutter/material.dart';

import '../api.dart';

class SettingsScreen extends StatefulWidget {
  const SettingsScreen({super.key, required this.settings, required this.onSave});

  final ServerSettings settings;
  final Future<void> Function(ServerSettings) onSave;

  @override
  State<SettingsScreen> createState() => _SettingsScreenState();
}

class _SettingsScreenState extends State<SettingsScreen> {
  late final TextEditingController _url = TextEditingController(text: widget.settings.url);
  late final TextEditingController _token = TextEditingController(text: widget.settings.token);
  late bool _allowHttp = widget.settings.allowHttp;
  bool _showToken = false;
  bool _busy = false;
  String? _message;
  bool _ok = false;

  @override
  void dispose() {
    _url.dispose();
    _token.dispose();
    super.dispose();
  }

  ServerSettings get _current =>
      ServerSettings(url: _url.text.trim(), token: _token.text.trim(), allowHttp: _allowHttp);

  Future<void> _test() async {
    setState(() {
      _busy = true;
      _message = null;
    });
    final api = NymraxApi(_current);
    try {
      final h = await api.health();
      // /health needs no token, so also read a protected route to check the token.
      await api.status();
      setState(() {
        _ok = true;
        _message = 'Connected. Nymrax ${h['version'] ?? ''}'
            '${h['demo'] == true ? ' (demo mode)' : ''}, model ${h['model'] ?? 'unknown'}.';
      });
    } on FormatException catch (e) {
      setState(() {
        _ok = false;
        _message = e.message;
      });
    } on ApiException catch (e) {
      setState(() {
        _ok = false;
        _message = e.message;
      });
    } finally {
      api.close();
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _save() async {
    try {
      normalizeBaseUrl(_url.text, allowHttp: _allowHttp);
    } on FormatException catch (e) {
      setState(() {
        _ok = false;
        _message = e.message;
      });
      return;
    }
    await widget.onSave(_current);
    if (!mounted) return;
    setState(() {
      _ok = true;
      _message = 'Saved.';
    });
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        Text('Settings', style: Theme.of(context).textTheme.headlineSmall),
        const SizedBox(height: 16),
        TextField(
          controller: _url,
          keyboardType: TextInputType.url,
          autocorrect: false,
          decoration: const InputDecoration(
              labelText: 'Server address',
              hintText: 'https://nymrax.example.net:9101',
              border: OutlineInputBorder()),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _token,
          obscureText: !_showToken,
          autocorrect: false,
          enableSuggestions: false,
          decoration: InputDecoration(
            labelText: 'API token (NYMRAX_API_TOKEN)',
            border: const OutlineInputBorder(),
            suffixIcon: IconButton(
              tooltip: _showToken ? 'Hide' : 'Show',
              icon: Icon(_showToken ? Icons.visibility_off : Icons.visibility),
              onPressed: () => setState(() => _showToken = !_showToken),
            ),
          ),
        ),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: const Text('Allow http on my home network'),
          subtitle: const Text('Only turn this on for a server on your own Wi-Fi or private VPN. '
              'http is not encrypted. Android also needs cleartext allowed in the manifest (see README).'),
          value: _allowHttp,
          onChanged: (v) => setState(() => _allowHttp = v),
        ),
        const SizedBox(height: 8),
        Row(children: [
          Expanded(
            child: OutlinedButton.icon(
              onPressed: _busy ? null : _test,
              icon: _busy
                  ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.wifi_tethering),
              label: const Text('Test connection'),
            ),
          ),
          const SizedBox(width: 12),
          Expanded(child: FilledButton(onPressed: _busy ? null : _save, child: const Text('Save'))),
        ]),
        if (_message != null) ...[
          const SizedBox(height: 16),
          Text(_message!, style: TextStyle(color: _ok ? scheme.primary : scheme.error)),
        ],
        const SizedBox(height: 24),
        Text('The token is stored in the phone\'s secure storage and is only ever sent to the address above.',
            style: Theme.of(context).textTheme.bodySmall),
      ],
    );
  }
}
