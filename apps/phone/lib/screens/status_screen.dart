import 'package:flutter/material.dart';

import '../api.dart';

class StatusScreen extends StatefulWidget {
  const StatusScreen({super.key, required this.api});

  final NymraxApi api;

  @override
  State<StatusScreen> createState() => _StatusScreenState();
}

class _StatusScreenState extends State<StatusScreen> {
  Map<String, dynamic>? _data;
  String? _error;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final d = await widget.api.status();
      if (mounted) setState(() => _data = d);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } on FormatException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Map<String, dynamic> _map(Object? o) => o is Map<String, dynamic> ? o : const {};
  List<Map<String, dynamic>> _list(Object? o) =>
      o is List ? o.whereType<Map<String, dynamic>>().toList() : const [];

  @override
  Widget build(BuildContext context) {
    final d = _data;
    final theme = Theme.of(context);
    final model = _map(d?['model']);
    final spend = _map(d?['spend']);
    final departments = _list(d?['departments']);
    final integrations = _list(d?['integrations']);
    final cap = (spend['cap_usd'] as num?)?.toDouble() ?? 0;
    final total = (spend['total_usd'] as num?)?.toDouble() ?? 0;
    return RefreshIndicator(
      onRefresh: _refresh,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.all(16),
        children: [
          Row(children: [
            Text('Status', style: theme.textTheme.headlineSmall),
            const Spacer(),
            IconButton(tooltip: 'Refresh', onPressed: _loading ? null : _refresh, icon: const Icon(Icons.refresh)),
          ]),
          if (_loading && d == null) const Center(child: CircularProgressIndicator()),
          if (_error != null) Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
          if (d != null) ...[
            Card(
              child: ListTile(
                title: Text('${model['provider'] ?? '?'} / ${model['name'] ?? '?'}'),
                subtitle: Text('${d['assistant'] ?? 'Nymrax'} ${d['version'] ?? ''}'
                    '${d['demo'] == true ? ' (demo mode)' : ''}'),
                trailing: Text('${d['pending_approvals'] ?? 0} pending'),
              ),
            ),
            Card(
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text('Spend today', style: theme.textTheme.titleSmall),
                  const SizedBox(height: 8),
                  LinearProgressIndicator(value: cap > 0 ? (total / cap).clamp(0.0, 1.0) : 0),
                  const SizedBox(height: 4),
                  Text(cap > 0
                      ? '\$${total.toStringAsFixed(2)} of \$${cap.toStringAsFixed(2)} daily cap'
                      : '\$${total.toStringAsFixed(2)} (no daily cap set)'),
                ]),
              ),
            ),
            if (departments.isNotEmpty) ...[
              Text('Departments', style: theme.textTheme.titleSmall),
              Wrap(spacing: 8, runSpacing: 4, children: [
                for (final dep in departments)
                  Chip(label: Text('${dep['label'] ?? dep['key']} (${dep['tier'] ?? ''})')),
              ]),
              const SizedBox(height: 12),
            ],
            if (integrations.isNotEmpty) ...[
              Text('Integrations', style: theme.textTheme.titleSmall),
              for (final i in integrations)
                ListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  leading: Icon(i['enabled'] == true ? Icons.check_circle : Icons.circle_outlined,
                      color: i['enabled'] == true ? Colors.green : theme.disabledColor),
                  title: Text(i['label']?.toString() ?? i['name']?.toString() ?? ''),
                  subtitle: Text(i['category']?.toString() ?? ''),
                ),
            ],
          ],
        ],
      ),
    );
  }
}
