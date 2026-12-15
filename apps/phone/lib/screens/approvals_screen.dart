import 'dart:convert';

import 'package:flutter/material.dart';

import '../api.dart';

class ApprovalsScreen extends StatefulWidget {
  const ApprovalsScreen({super.key, required this.api});

  final NymraxApi api;

  @override
  State<ApprovalsScreen> createState() => _ApprovalsScreenState();
}

class _ApprovalsScreenState extends State<ApprovalsScreen> {
  List<Map<String, dynamic>> _pending = const [];
  bool _loading = true;
  String? _error;
  final _busyIds = <String>{};

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  List<Map<String, dynamic>> _records(Object? raw) =>
      raw is List ? raw.whereType<Map<String, dynamic>>().toList() : const [];

  Future<void> _refresh() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final r = await widget.api.approvals();
      if (!mounted) return;
      setState(() => _pending = _records(r['pending']));
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } on FormatException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _decide(Map<String, dynamic> rec, {required bool approve}) async {
    final id = rec['queue_id'].toString();
    final reason = await _askReason(approve: approve, summary: rec['summary']?.toString() ?? id);
    if (reason == null) return; // cancelled
    setState(() => _busyIds.add(id));
    try {
      await widget.api.decide(id, approve: approve, reason: reason);
      if (!mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(approve ? 'Approved.' : 'Rejected.')));
      await _refresh();
    } on ApiException catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    } finally {
      if (mounted) setState(() => _busyIds.remove(id));
    }
  }

  Future<String?> _askReason({required bool approve, required String summary}) {
    final controller = TextEditingController();
    return showDialog<String>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(approve ? 'Approve this?' : 'Reject this?'),
        content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(summary),
          const SizedBox(height: 12),
          TextField(
            controller: controller,
            decoration: const InputDecoration(labelText: 'Reason (optional)', border: OutlineInputBorder()),
          ),
        ]),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
          FilledButton(
              onPressed: () => Navigator.pop(context, controller.text.trim()),
              child: Text(approve ? 'Approve' : 'Reject')),
        ],
      ),
    );
  }

  void _showDetails(Map<String, dynamic> rec) {
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (context) => DraggableScrollableSheet(
        expand: false,
        builder: (context, scroll) => ListView(controller: scroll, padding: const EdgeInsets.all(16), children: [
          Text(rec['summary']?.toString() ?? '', style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: 8),
          Text('Kind: ${rec['action_kind']}   Requested by: ${rec['requested_by']}'),
          const Divider(height: 24),
          SelectableText(const JsonEncoder.withIndent('  ').convert(rec['payload'] ?? const {})),
        ]),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return RefreshIndicator(
      onRefresh: _refresh,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.all(16),
        children: [
          Row(children: [
            Text('Approvals', style: Theme.of(context).textTheme.headlineSmall),
            const Spacer(),
            IconButton(tooltip: 'Refresh', onPressed: _loading ? null : _refresh, icon: const Icon(Icons.refresh)),
          ]),
          if (_loading && _pending.isEmpty) const Center(child: CircularProgressIndicator()),
          if (_error != null) Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
          if (!_loading && _error == null && _pending.isEmpty)
            const Padding(padding: EdgeInsets.all(24), child: Center(child: Text('Nothing is waiting for you.'))),
          for (final rec in _pending)
            Card(
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(rec['summary']?.toString() ?? '(no summary)',
                      style: Theme.of(context).textTheme.titleSmall),
                  const SizedBox(height: 4),
                  Text('${rec['action_kind']} - ${rec['queue_id']}', style: Theme.of(context).textTheme.bodySmall),
                  const SizedBox(height: 8),
                  Row(children: [
                    TextButton(onPressed: () => _showDetails(rec), child: const Text('Details')),
                    const Spacer(),
                    if (_busyIds.contains(rec['queue_id'].toString()))
                      const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
                    else ...[
                      OutlinedButton(onPressed: () => _decide(rec, approve: false), child: const Text('Reject')),
                      const SizedBox(width: 8),
                      FilledButton(onPressed: () => _decide(rec, approve: true), child: const Text('Approve')),
                    ],
                  ]),
                ]),
              ),
            ),
        ],
      ),
    );
  }
}
