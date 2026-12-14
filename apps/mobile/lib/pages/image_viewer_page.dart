import 'package:flutter/material.dart';
import '../theme/avera_tokens.dart';
import '../widgets/glass_kit.dart';

/// Fullscreen interactive still/photo viewer with pinch-zoom & horizontal swipe.
class ImageViewerPage extends StatefulWidget {
  const ImageViewerPage({
    super.key,
    required this.urls,
    this.initialIndex = 0,
    this.title = '',
  });

  final List<String> urls;
  final int initialIndex;
  final String title;

  @override
  State<ImageViewerPage> createState() => _ImageViewerPageState();
}

class _ImageViewerPageState extends State<ImageViewerPage> {
  late final PageController _ctrl;
  late int _index;

  @override
  void initState() {
    super.initState();
    _index = widget.initialIndex.clamp(0, widget.urls.isEmpty ? 0 : widget.urls.length - 1);
    _ctrl = PageController(initialPage: _index);
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final top = MediaQuery.paddingOf(context).top;
    return Scaffold(
      backgroundColor: Colors.black,
      body: Stack(
        children: [
          PageView.builder(
            controller: _ctrl,
            itemCount: widget.urls.length,
            onPageChanged: (i) => setState(() => _index = i),
            itemBuilder: (_, i) => InteractiveViewer(
              minScale: 0.8,
              maxScale: 4.0,
              child: Center(
                child: AveraCachedImage(
                  url: widget.urls[i],
                  fit: BoxFit.contain,
                ),
              ),
            ),
          ),
          Positioned(
            top: top + 10,
            left: 14,
            right: 14,
            child: Row(
              children: [
                const GlassBack(scrim: true),
                const SizedBox(width: 10),
                Expanded(
                  child: Text(
                    '${widget.title} (${_index + 1}/${widget.urls.length})',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 14,
                      fontWeight: FontWeight.w600,
                      color: AveraTokens.textPrimary,
                      shadows: kPillTextShadows,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
