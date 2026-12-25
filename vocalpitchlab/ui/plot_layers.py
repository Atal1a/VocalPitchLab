"""Bounded raster tiles presented as independent scene graph textures."""
from collections import OrderedDict
import math
import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPainterPath, QPen
from PySide6.QtQuick import QQuickItem, QSGSimpleTextureNode, QSGTexture

from vocalpitchlab.ui.localization import localized
from vocalpitchlab.ui.plot_support import beat_period, grid_ticks


class RasterLayer(QQuickItem):
    """An immutable image; moving the item never rerasterizes or uploads it."""
    def __init__(self, parent, image, width=None, height=None, source=None):
        super().__init__(parent)
        self.image = image
        self.source = source
        self._texture = None
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setAcceptHoverEvents(False)
        self.setFlag(QQuickItem.Flag.ItemHasContents, True)
        self.setWidth(image.width()/image.devicePixelRatio() if width is None else width)
        self.setHeight(image.height()/image.devicePixelRatio() if height is None else height)
        self.widthChanged.connect(self.update)
        self.heightChanged.connect(self.update)

    def updatePaintNode(self, node, data):
        if node is None:
            node = QSGSimpleTextureNode()
            self._texture = self.window().createTextureFromImage(self.image)
            node.setTexture(self._texture)
            node.setOwnsTexture(True)
            node.setFiltering(QSGTexture.Filtering.Linear)
        if self.source is not None:
            node.setSourceRect(self.source)
        node.setRect(self.boundingRect())
        return node


class ImageCache:
    def __init__(self, limit=24*1024**2):
        self.limit = limit
        self.images = OrderedDict()
        self.bytes = 0

    def clear(self):
        self.images.clear();self.bytes = 0

    def get(self, key, create):
        if key not in self.images:
            image = create()
            size = image.sizeInBytes()
            if size > self.limit:
                return image
            while self.images and (self.bytes+size > self.limit or len(self.images) >= 32):
                _, old = self.images.popitem(last=False);self.bytes -= old.sizeInBytes()
            self.images[key] = image;self.bytes += size
        self.images.move_to_end(key)
        return self.images[key]


class PlotLayers:
    TILE = 512
    BLEED = 3

    def __init__(self, owner, note_label):
        self.owner = owner
        self.note_label = note_label
        self.active = False
        self.root = QQuickItem(owner);self.root.setClip(True);self.root.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.root.setZ(1)
        self.parts = {}
        self.tiles = {}
        self.highlights = {}
        self.images = ImageCache()
        self.key = self.background_key = None
        self.sources = None
        self.tile_builds = 0
        self.tile_build_ms = []
        self.last_sync_ms = 0.
        self.sync_ms = []
        self.curve_key = None
        self.track_tiles = {}
        self.track_keys = {}
        self.track_images = {}
        self.track_series = {}
        self.track_song = None

    @staticmethod
    def retire(item):
        item.setVisible(False);item.setParentItem(None);item.deleteLater()

    def _drop(self, mapping):
        for entry in mapping.values():
            self.retire(entry[-1])
        mapping.clear()

    def hide(self, release=False):
        self.active = False;self.root.setVisible(False)
        for name in ['keyboard', 'readout', 'notes_hint']:
            if name in self.parts:self.parts[name][-1].setVisible(False)
        if release:
            self._drop(self.tiles);self._drop(self.highlights);self._drop(self.parts)
            self._drop(self.track_tiles);self.track_tiles.clear();self.track_keys.clear()
            for cache in self.track_images.values():cache.clear()
            self.track_images.clear();self.track_series.clear()
            self.track_song = None;self.key = self.background_key = None;self.sources = None
            self.images.clear()

    def _image(self, width, height, draw):
        image = QImage(max(1,math.ceil(width*self.dpr)),max(1,math.ceil(height*self.dpr)),QImage.Format.Format_ARGB32_Premultiplied)
        if image.isNull():raise MemoryError('Cannot allocate a plot image')
        image.setDevicePixelRatio(self.dpr);image.fill(0)
        painter = QPainter(image);painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        try:draw(painter)
        finally:painter.end()
        return image

    def _part(self, name, key, create, parent=None, x=0., y=0., width=None, height=None):
        parent = self.root if parent is None else parent
        previous = self.parts.get(name)
        if previous is None or previous[0] != key:
            if previous is not None:self.retire(previous[-1])
            item = RasterLayer(parent, create(), width, height)
            self.parts[name] = (key,item)
        else:item = previous[-1]
        item.setVisible(True);item.setPosition(QPointF(x,y))
        if width is not None:item.setWidth(width)
        if height is not None:item.setHeight(height)
        return item

    def _line_image(self, color, width, height):
        def draw(p):
            p.setPen(QPen(QColor(color),width))
            p.drawLine(QPointF(1.5,0),QPointF(1.5,height))
        return self._image(3,height,draw)

    def _tile(self, index, selected=None, top=0., bottom=None):
        b = self.owner._controller
        bottom = self.h if bottom is None else bottom
        lo = (index*self.TILE-self.BLEED)/self.scale
        hi = ((index+1)*self.TILE+self.BLEED)/self.scale
        notes = [n for n in (b.notes if selected is None else selected) if n['end'] >= lo and n['start'] <= hi]
        def draw(p):
            p.translate(self.BLEED-index*self.TILE,-self.y0-top)
            path = QPainterPath()
            if b.show_blocks:
                nh = self.owner.block_height(self.h)
                for n in notes:
                    rect = QRectF(n['start']*self.scale,self.y(n['midi'])-nh/2,max(1.5,(n['end']-n['start'])*self.scale),nh)
                    self.owner.draw_block(p,rect,b.dark,selected is not None)
                    if selected is not None:path.addRect(rect)
            if b.show_curve:
                if selected is not None:
                    if path.isEmpty():return
                    p.setClipPath(path,Qt.ClipOperation.IntersectClip)
                self.owner.draw_detail_curve(p,self.span,self.w,self.h,lo,hi,lambda t:t*self.scale,b.dark)
        start = time.perf_counter()
        image = self._image(self.TILE+2*self.BLEED,bottom-top,draw)
        if selected is None:
            self.tile_builds += 1;self.tile_build_ms.append((time.perf_counter()-start)*1000)
        return image

    def paint_background(self, p):
        b = self.owner._controller
        p.fillRect(self.owner.boundingRect(),QColor('#202226' if b.dark else '#ffffff'))
        p.save();p.setClipRect(QRectF(self.x0,self.y0,self.w,self.h))
        self.paint_grid(p,self.x0,self.w,self.h,self.y,self.row_tint)
        p.restore()

    @staticmethod
    def label_step(row):
        # Align the scale with C at every octave, even in the short preview.
        for step in (1,2,3,4,6):
            if step*row >= 13:
                return step
        return 12*math.ceil(13/(12*row))

    def paint_grid(self, p, x0, w, h, y, row_tint):
        b = self.owner._controller
        height = h/(b.high-b.low)
        step = self.label_step(height) if height < 8 else 1
        grid = QPen(QColor('#2b2e34' if b.dark else '#edf0f3'),.5)
        octave = QPen(QColor('#39404a' if b.dark else '#e1e7ee'),.8)
        for midi in range(math.floor(b.low),math.ceil(b.high)+1):
            row = QRectF(x0,y(midi+.5),w,height)
            if step == 1 and midi%12 in [1,3,6,8,10]:
                p.fillRect(row,QColor('#23262c' if b.dark else '#f7f8fa'))
            if row_tint == midi:
                tint = QColor('#6badff' if b.dark else '#0071e3');tint.setAlpha(24 if b.dark else 16);p.fillRect(row,tint)
            if midi%step == 0:
                p.setPen(octave if step > 1 and midi%12 == 0 else grid)
                p.drawLine(QPointF(x0,y(midi)),QPointF(x0+w,y(midi)))

    def paint_keyboard(self, p, top, h, pitches):
        b = self.owner._controller
        p.setFont(QFont('Microsoft YaHei',9))
        height = h/(b.high-b.low)
        step = self.label_step(height)
        y = lambda m: top+(b.high-m)*height
        bg = '#202226' if b.dark else '#ffffff'
        keys = range(math.floor(b.low),math.ceil(b.high)+1)
        for midi in keys:
            row = QRectF(3,y(midi+.5)+.5,55,max(0,height-1))
            color = ('#29364c' if b.dark else '#eaf0f8') if midi%12 in [1,3,6,8,10] else bg
            p.fillRect(row,QColor(color))
            if midi in pitches:
                p.fillRect(QRectF(3,y(midi+.5),55,height),QColor('#3c6795' if b.dark else '#d0e5ff'))
        # Draw the text above the keys, reserving space for hovered and played notes.
        labels = []
        for midi in pitches:
            if midi is not None and top+8 <= y(midi) <= top+h-8 and all(abs(midi-m) >= step for m in labels):
                labels.append(midi)
        for midi in keys:
            selected = midi in labels
            if not selected and (midi%step or any(abs(midi-m) < step for m in labels)):
                continue
            if top+8 <= y(midi) <= top+h-8:
                p.setPen(QColor(('#91c6ff' if b.dark else '#0069d2') if selected else ('#9eaec5' if b.dark else '#72809a')))
                p.drawText(QRectF(3,y(midi)-9,50,18),Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter,self.note_label(midi))

    def _keyboard(self, pitches):
        return self._image(58,self.h,lambda p:self.paint_keyboard(p,0,self.h,pitches))

    def _readout(self, labels):
        b = self.owner._controller;box_w = 116*len(labels)
        def draw(p):
            p.translate(1,1)
            p.setPen(QPen(QColor('#4b5665' if b.dark else '#d4dee8'),.8))
            p.setBrush(QColor('#ed29333f' if b.dark else '#f4f4f8fc'));p.drawRoundedRect(QRectF(0,0,box_w,48),14,14)
            for i,(caption,value,detail) in enumerate(labels):
                cx = i*116+12
                font = QFont('Microsoft YaHei');font.setPixelSize(11);p.setFont(font);p.setPen(QColor('#9eaec5' if b.dark else '#72809a'))
                p.drawText(QRectF(cx,5,94,14),Qt.AlignmentFlag.AlignVCenter,caption)
                font.setPixelSize(18);font.setBold(True);p.setFont(font);p.setPen(QColor('#b3d7ff' if b.dark else '#174c82'))
                p.drawText(QRectF(cx,20,52,24),Qt.AlignmentFlag.AlignVCenter,value)
                font.setPixelSize(11);font.setBold(False);p.setFont(font);p.setPen(QColor('#9eaec5' if b.dark else '#72809a'))
                p.drawText(QRectF(cx+50,20,50,24),Qt.AlignmentFlag.AlignVCenter,detail)
                if i:
                    p.setPen(QPen(QColor('#46505c' if b.dark else '#dae2eb'),.7));p.drawLine(QPointF(cx-12,10),QPointF(cx-12,38))
        return self._image(box_w+2,50,draw)

    def _multi(self):
        b = self.owner._controller
        return bool(b and hasattr(b, 'plot_tracks') and getattr(b, 'track_states', None)
                    and isinstance(getattr(b, 'song', None), dict) and b.song.get('tracks'))

    def _clear_multi(self):
        for key in list(self.track_tiles):
            self.retire(self.track_tiles.pop(key)[-1])
        for cache in self.track_images.values():cache.clear()
        self.track_images.clear();self.track_keys.clear();self.track_series.clear();self.track_song = None

    def _clear_legacy(self):
        self._drop(self.tiles);self._drop(self.highlights)
        self.tiles.clear();self.highlights.clear();self.images.clear()
        self.key = self.background_key = None;self.sources = None

    def _sync_notes_hint(self, b):
        if not (getattr(b, 'tracks_need_notes', None) and b.tracks_need_notes()):
            if 'notes_hint' in self.parts: self.parts['notes_hint'][-1].setVisible(False)
            return 0
        text = localized(b.settings.get('language'), '点击底部「音轨」→「提取音符」可显示主音')
        font = QFont('Microsoft YaHei'); font.setPixelSize(11)
        width = QFontMetrics(font).horizontalAdvance(text) + 20
        def draw(p):
            p.setPen(QPen(QColor('#4b5665' if b.dark else '#d4dee8'), .8))
            p.setBrush(QColor('#ed29333f' if b.dark else '#f4f4f8fc'))
            p.drawRoundedRect(QRectF(.5, .5, width-1, 25), 8, 8)
            p.setFont(font); p.setPen(QColor('#60aaff' if b.dark else '#0071e3'))
            p.drawText(QRectF(10, 0, width-20, 26), Qt.AlignmentFlag.AlignVCenter, text)
        self._part('notes_hint', (text, b.dark, self.dpr), lambda: self._image(width, 26, draw), self.owner, 10, 12).setZ(5)
        return width

    def _readout_x(self, x, t, width, hint_width):
        low = max(self.x0, 18 + hint_width) if hint_width else self.x0
        return min(self.x0 + self.w - width, max(low, x(t) - width/2))

    def sync(self):
        started = time.perf_counter();owner = self.owner;b = owner._controller
        if not b or not b.song or owner.window() is None:
            self.hide(release=not b or not b.song);return False
        if self._multi():
            return self.sync_multi(started)
        if self.track_tiles or self.track_song is not None:
            self._clear_multi();self._drop(self.parts);self.parts.clear()
        if not b.series:
            self.hide(release=not b or not b.song);return False
        self.x0,self.y0,self.w,self.h = owner.geometry_values()
        self.dpr = owner.window().devicePixelRatio()
        visible_bytes = (math.ceil(self.w/self.TILE)+1)*(self.TILE+2*self.BLEED)*self.h*self.dpr**2*4
        if visible_bytes > 24*1024**2 or self.h*self.dpr > 8192:
            self.hide();return False
        self.active = True;self.root.setVisible(True)
        self.root.setPosition(QPointF(self.x0,self.y0));self.root.setWidth(self.w);self.root.setHeight(self.h)
        left,right = b.x_range();self.span = min(b.span or b.song['duration'],b.song['duration']);self.scale = self.w/self.span
        self.y = lambda value:self.y0+(b.high-value)/(b.high-b.low)*self.h
        x = lambda t:self.x0+(t-left)*self.scale
        context = owner.interaction_context(left,right,x,self.y,self.x0,self.y0,self.w,self.h)
        times,values = owner.curve_samples(b.primary,self.span,self.w) if b.show_curve else b.series[b.primary]
        reliability = b.curve_reliability.get(b.primary)
        key = (id(b.song),b.song['duration'],id(times),id(values),id(b.notes),id(b.loudness[0]),id(b.loudness[1]),
               id(reliability[0]) if reliability is not None else None,id(reliability[1]) if reliability is not None else None,
               self.span,self.w,self.h,b.low,b.high,self.dpr,b.dark,b.show_blocks,b.show_curve,b.settings.get('cleanCurve',True))
        if key != self.key:
            self._drop(self.tiles);self._drop(self.highlights);self.images.clear();self.key = key
            self.sources = (b.song,times,values,b.notes,b.loudness,reliability)
        self.row_tint = context['key_pitch'] if context['key_notes'] else None
        bg_key = (self.x0,self.y0,self.w,self.h,b.low,b.high,b.dark,self.dpr,self.row_tint)
        if bg_key != self.background_key:
            self.background_key = bg_key;owner.update()
        first = max(0,math.floor(left*self.scale/self.TILE))
        last = min(math.ceil(b.song['duration']*self.scale/self.TILE),math.ceil(right*self.scale/self.TILE))
        visible_tiles = set(range(first,last))
        for index in list(self.tiles):
            if index not in visible_tiles:self.retire(self.tiles.pop(index)[-1])
        builds_before = self.tile_builds
        for index in sorted(visible_tiles):
            if index not in self.tiles:
                image = self.images.get(index,lambda index=index:self._tile(index))
                source = QRectF(self.BLEED*self.dpr,0,self.TILE*self.dpr,self.h*self.dpr)
                item = RasterLayer(self.root,image,self.TILE,self.h,source);item.setZ(2)
                self.tiles[index] = (index,item)
            self.tiles[index][-1].setPosition(QPointF(index*self.TILE-left*self.scale,0))
        if self.tile_builds == builds_before and last*self.TILE < b.song['duration']*self.scale:
            self.images.get(last,lambda:self._tile(last))
        selected = [n for n in context['visible'] if b.show_blocks and
                    (n is context['hovered'] or n is context['active'] or n['midi']==context['key_pitch'])]
        for index in list(self.highlights):
            if index not in visible_tiles:self.retire(self.highlights.pop(index)[-1])
        for index in sorted(visible_tiles):
            chosen = [n for n in selected if n['end']*self.scale >= index*self.TILE-3 and n['start']*self.scale <= (index+1)*self.TILE+3]
            previous = self.highlights.get(index)
            selected_key = tuple(id(n) for n in chosen)
            if not chosen:
                if previous:self.retire(self.highlights.pop(index)[-1])
                continue
            nh = self.owner.block_height(self.h)
            top = max(0,math.floor(min(self.y(n['midi'])-self.y0-nh/2-2 for n in chosen)))
            bottom = min(self.h,math.ceil(max(self.y(n['midi'])-self.y0+nh/2+2 for n in chosen)))
            if bottom <= top:continue
            if previous is None or previous[0] != selected_key:
                if previous:self.retire(previous[-1])
                image = self._tile(index,chosen,top,bottom)
                source = QRectF(self.BLEED*self.dpr,0,self.TILE*self.dpr,(bottom-top)*self.dpr)
                item = RasterLayer(self.root,image,self.TILE,bottom-top,source);item.setZ(3)
                self.highlights[index] = (selected_key,item)
            self.highlights[index][-1].setPosition(QPointF(index*self.TILE-left*self.scale,top))
        pitches = [context['highlighted_pitch']]
        if b.preview_note is not None and time.monotonic() < b.preview_until:pitches.append(b.preview_note)
        self._part('keyboard',(bg_key,tuple(pitches)),lambda:self._keyboard(pitches),owner,0,self.y0).setZ(4)
        self._sync_grid(left,right,bg_key)
        self._sync_loop(b,left,bg_key)
        color = '#60aaff' if b.dark else '#0071e3'
        self._part('cursor',(color,self.h,self.dpr),lambda:self._line_image(color,1.3,self.h),
                   x=(b.t-left)*self.scale-1.5).setZ(7)
        guide = context['hovered'] or (min(context['key_notes'],key=lambda n:n['start']) if context['key_notes'] else None)
        if guide:
            color = QColor('#77b8ff' if b.dark else '#318ce8')
            if context['key_pitch'] is not None:color.setAlpha(100)
            def draw_guide(p):
                pen = QPen(color,.8 if context['key_pitch'] is not None else 1);pen.setStyle(Qt.PenStyle.DashLine);p.setPen(pen)
                p.drawLine(QPointF(0,1.5),QPointF(self.w,1.5))
            item = self._part('guide',(bg_key,color.rgba(),context['key_pitch'] is not None),lambda:self._image(self.w,3,draw_guide),
                              x=0,y=self.y(guide['midi'])-self.y0-1.5)
            item.setZ(4)
            # Clip only the guide's extent; the source image and dash pattern stay fixed.
            item.setWidth(max(0,min(self.w,(guide['start']-left)*self.scale)))
            item.source = QRectF(0,0,item.width()*self.dpr,3*self.dpr)
            item.setClip(True)
        elif 'guide' in self.parts:self.parts['guide'][-1].setVisible(False)
        hint_width = self._sync_notes_hint(b)
        playback = b.playback;labels = []
        if b.settings['liveNotes']:labels.append((localized(b.settings.get('language'), '主音'),playback['mainNote'],''))
        if b.settings['liveCurve']:
            parts = playback['pitch'].split(' ',1);labels.append((localized(b.settings.get('language'), '曲线'),parts[0],parts[1] if len(parts)>1 else ''))
        if labels:
            width = 116*len(labels);bx = self._readout_x(x, b.t, width, hint_width)
            self._part('readout',(tuple(labels),b.dark,self.dpr),lambda:self._readout(labels),owner,bx-1,max(2,self.y0-56)-1).setZ(5)
        elif 'readout' in self.parts:self.parts['readout'][-1].setVisible(False)
        self.last_sync_ms = (time.perf_counter()-started)*1000
        # Bounded diagnostics also used by the repeatable benchmark.
        self.sync_ms.append(self.last_sync_ms)
        if len(self.sync_ms)>2048:del self.sync_ms[:1024]
        if len(self.tile_build_ms)>256:del self.tile_build_ms[:128]
        return True

    def _track_tile(self, track_id, layer, index):
        def draw(p):
            p.translate(self.BLEED-index*self.TILE, 0)
            self._draw_track_layer(p, layer, index)
        return self._image(self.TILE+2*self.BLEED, self.h, draw)

    def _draw_track_layer(self, p, layer, index):
        b = self.owner._controller
        color = QColor(layer['color'])
        px0, px1 = index*self.TILE, (index+1)*self.TILE
        if b.show_blocks and layer['notes']:
            nh = self.owner.block_height(self.h)
            fill = QColor(color); fill.setAlphaF(.34)
            p.setPen(QPen(color, .9)); p.setBrush(fill)
            for note in layer['notes']:
                start = note['start']*self.scale; end = note['end']*self.scale
                if end < px0-self.BLEED or start > px1+self.BLEED:
                    continue
                rect = QRectF(start, (b.high-note['midi'])/(b.high-b.low)*self.h-nh/2,
                              max(1.5, end-start), nh)
                p.drawRoundedRect(rect, min(3., rect.height()/2), min(3., rect.height()/2))
        if b.show_curve:
            times, values = self.owner.curve_samples(layer['primary'], self.span, self.w, layer['series'])
            if len(times) >= 2:
                lo_t = (px0-self.BLEED)/self.scale; hi_t = (px1+self.BLEED)/self.scale
                start = max(0, int(np.searchsorted(times, lo_t))-1)
                stop = min(len(times), int(np.searchsorted(times, hi_t))+1)
                if stop-start >= 2:
                    pen = QPen(color, 2.1 if layer.get('active') else 1.5)
                    pen.setCapStyle(Qt.PenCapStyle.RoundCap); pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                    p.setPen(pen); p.setBrush(Qt.BrushStyle.NoBrush)
                    path = QPainterPath(); drawing = False
                    scale_y = self.h/max(1e-6, b.high-b.low)
                    for t, v in zip(times[start:stop], values[start:stop]):
                        if not np.isfinite(v):
                            drawing = False; continue
                        point = QPointF(float(t)*self.scale, (b.high-float(v))*scale_y)
                        if drawing: path.lineTo(point)
                        else: path.moveTo(point); drawing = True
                    p.drawPath(path)

    def sync_multi(self, started=None):
        owner = self.owner; b = owner._controller
        if started is None:started = time.perf_counter()
        if self.tiles or self.highlights or self.key is not None:
            self._clear_legacy();self._drop(self.parts);self.parts.clear()
        self.x0, self.y0, self.w, self.h = owner.geometry_values()
        self.dpr = owner.window().devicePixelRatio()
        visible_bytes = (math.ceil(self.w/self.TILE)+1)*(self.TILE+2*self.BLEED)*self.h*self.dpr**2*4
        if visible_bytes > 24*1024**2 or self.h*self.dpr > 8192:
            self.hide(); return False
        self.active = True; self.root.setVisible(True)
        self.root.setPosition(QPointF(self.x0, self.y0)); self.root.setWidth(self.w); self.root.setHeight(self.h)
        left, right = b.x_range()
        self.span = min(b.span or b.song['duration'], b.song['duration'])
        self.scale = self.w/self.span
        self.y = lambda value: self.y0+(b.high-value)/(b.high-b.low)*self.h
        x = lambda t: self.x0+(t-left)*self.scale
        context = owner.interaction_context(left, right, x, self.y, self.x0, self.y0, self.w, self.h)
        if self.track_song is not b.song:
            self._drop(self.parts); self._drop(self.track_tiles); self.track_tiles.clear()
            self.track_keys.clear(); self.track_images.clear(); self.track_series.clear()
            self.track_song = b.song; self.background_key = None; self.key = None; self.sources = None
        layers = b.plot_tracks()
        layer_by_id = {row['id']: row for row in layers}
        for track_id, layer in layer_by_id.items():
            reliability = layer.get('reliability')
            track_key = (id(layer['series'][0]), id(layer['series'][1]), id(layer['notes']),
                         id(layer['loudness'][0]), id(layer['loudness'][1]),
                         id(reliability[0]) if reliability is not None else None,
                         id(reliability[1]) if reliability is not None else None,
                         self.span, self.w, self.h, b.low, b.high, self.dpr, b.dark,
                         b.show_blocks, b.show_curve, layer['color'], layer['primary'])
            if self.track_keys.get(track_id) != track_key:
                for key in [item for item in self.track_tiles if item[0] == track_id]:
                    self.retire(self.track_tiles.pop(key)[-1])
                self.track_keys[track_id] = track_key
                self.track_series[track_id] = layer
                self.track_images[track_id] = ImageCache(limit=8*1024**2)
        self.row_tint = context['key_pitch'] if context['key_notes'] else None
        bg_key = (self.x0, self.y0, self.w, self.h, b.low, b.high, b.dark, self.dpr, self.row_tint, left, self.span)
        if bg_key != self.background_key:
            self.background_key = bg_key; owner.update()
        first = max(0, math.floor(left*self.scale/self.TILE))
        last = min(math.ceil(b.song['duration']*self.scale/self.TILE), math.ceil(right*self.scale/self.TILE))
        visible_tiles = set(range(first, last))
        source = QRectF(self.BLEED*self.dpr, 0, self.TILE*self.dpr, self.h*self.dpr)
        for track_id, layer in layer_by_id.items():
            cache = self.track_images[track_id]
            for index in sorted(visible_tiles):
                key = (track_id, index)
                if key not in self.track_tiles:
                    if index not in cache.images:
                        self.tile_builds += 1
                    image = cache.get(index, lambda index=index, tid=track_id, row=layer: self._track_tile(tid, row, index))
                    item = RasterLayer(self.root, image, self.TILE, self.h, source)
                    self.track_tiles[key] = (self.track_keys[track_id], item)
                item = self.track_tiles[key][-1]
                item.setPosition(QPointF(index*self.TILE-left*self.scale, 0))
                item.setVisible(True); item.setOpacity(float(layer.get('opacity', 1.)))
                item.setZ(3 if layer.get('active') else 2)
            for key in [item for item in self.track_tiles if item[0] == track_id and item[1] not in visible_tiles]:
                self.retire(self.track_tiles.pop(key)[-1])
        for track_id in {item[0] for item in self.track_tiles}:
            if track_id not in layer_by_id:
                for key in [item for item in self.track_tiles if item[0] == track_id]:
                    self.track_tiles[key][-1].setVisible(False)
        pitches = [context['highlighted_pitch']]
        if b.preview_note is not None and time.monotonic() < b.preview_until:
            pitches.append(b.preview_note)
        self._part('keyboard', (bg_key, tuple(pitches)), lambda: self._keyboard(pitches), owner, 0, self.y0).setZ(4)
        self._sync_grid(left, right, bg_key)
        self._sync_loop(b, left, bg_key)
        color = '#60aaff' if b.dark else '#0071e3'
        self._part('cursor', (color, self.h, self.dpr), lambda: self._line_image(color, 1.3, self.h),
                   x=(b.t-left)*self.scale-1.5).setZ(7)
        guide = context['hovered'] or (min(context['key_notes'], key=lambda n: n['start']) if context['key_notes'] else None)
        if guide:
            color = QColor('#77b8ff' if b.dark else '#318ce8')
            if context['key_pitch'] is not None:color.setAlpha(100)
            def draw_guide(p):
                pen = QPen(color, .8 if context['key_pitch'] is not None else 1);pen.setStyle(Qt.PenStyle.DashLine);p.setPen(pen)
                p.drawLine(QPointF(0, 1.5), QPointF(self.w, 1.5))
            item = self._part('guide', (bg_key, color.rgba(), context['key_pitch'] is not None),
                              lambda: self._image(self.w, 3, draw_guide), x=0, y=self.y(guide['midi'])-self.y0-1.5)
            item.setZ(4)
            item.setWidth(max(0, min(self.w, (guide['start']-left)*self.scale)))
            item.source = QRectF(0, 0, item.width()*self.dpr, 3*self.dpr)
            item.setClip(True)
        elif 'guide' in self.parts:
            self.parts['guide'][-1].setVisible(False)
        hint_width = self._sync_notes_hint(b)
        playback = b.playback;labels = []
        if b.settings['liveNotes']:labels.append((localized(b.settings.get('language'), '主音'), playback['mainNote'], ''))
        if b.settings['liveCurve']:
            parts = playback['pitch'].split(' ', 1);labels.append((localized(b.settings.get('language'), '曲线'), parts[0], parts[1] if len(parts) > 1 else ''))
        if labels:
            width = 116*len(labels);bx = self._readout_x(x, b.t, width, hint_width)
            self._part('readout', (tuple(labels), b.dark, self.dpr), lambda: self._readout(labels), owner, bx-1, max(2, self.y0-56)-1).setZ(5)
        elif 'readout' in self.parts:
            self.parts['readout'][-1].setVisible(False)
        self.last_sync_ms = (time.perf_counter()-started)*1000
        self.sync_ms.append(self.last_sync_ms)
        if len(self.sync_ms) > 2048:del self.sync_ms[:1024]
        if len(self.tile_build_ms) > 256:del self.tile_build_ms[:128]
        return True

    def _sync_grid(self,left,right,key):
        b = self.owner._controller
        beats = getattr(b,'beat_times',None);bpm = getattr(b,'bpm',None)
        times,is_bar = grid_ticks(left,right,self.span,beats,beat_period(beats,bpm),
                                  getattr(b,'grid_phase',0),int(b.settings.get('beatsPerBar',4)),self.w)
        beat_color = '#2b2e34' if b.dark else '#edf0f3'
        bar_color = '#454a54' if b.dark else '#d6dbe3'
        used = 0
        for tick,bar in zip(times,is_bar):
            color = bar_color if bar else beat_color
            # Slots are reused; naming by beat index would grow without bound.
            self._part(f'grid-{used}',(bool(bar),color,self.h,self.dpr),
                       lambda color=color:self._line_image(color,.5,self.h),
                       x=(tick-left)*self.scale-1.5).setZ(0)
            used += 1
        for name,entry in self.parts.items():
            if name.startswith('grid-') and int(name[5:])>=used:entry[-1].setVisible(False)

    def _sync_loop(self,b,left,key):
        if not b.loop:
            for name,entry in self.parts.items():
                if name.startswith('loop-'):entry[-1].setVisible(False)
            return
        def fill(p):p.fillRect(QRectF(0,0,1,1),QColor('#124c97ff'))
        self._part('loop-fill',True,lambda:self._image(1,1,fill),x=(b.loop_a-left)*self.scale,
                   width=(b.loop_b-b.loop_a)*self.scale,height=self.h).setZ(1)
        color = '#6badff' if b.dark else '#0071e3'
        for edge,label in [(b.loop_a,'A'),(b.loop_b,'B')]:
            px = (edge-left)*self.scale
            self._part('loop-line-'+label,(color,self.h,self.dpr),lambda:self._line_image(color,1.3,self.h),x=px-1.5).setZ(5)
            def draw(p,label=label):
                p.setFont(QFont('Microsoft YaHei',9));p.setPen(QPen(QColor(color),1.3));p.setBrush(QColor(color))
                p.drawRoundedRect(QRectF(1,1,16,20),4,4);p.setPen(QColor('#101834' if b.dark else '#ffffff'))
                p.drawText(QRectF(1,1,16,20),Qt.AlignmentFlag.AlignCenter,label)
            self._part('loop-cap-'+label,(color,self.dpr,b.dark),lambda:self._image(18,22,draw),x=px-9,y=-1).setZ(6)

    def statistics(self):
        resident = {id(image):image for image in self.images.images.values()}
        cached_tiles = len(self.images.images); cache_bytes = self.images.bytes
        for cache in getattr(self, 'track_images', {}).values():
            cached_tiles += len(cache.images); cache_bytes += cache.bytes
            for image in cache.images.values():
                resident[id(image)] = image
        for mapping in [self.tiles,self.highlights,self.parts,getattr(self,'track_tiles',{})]:
            for entry in mapping.values():
                image = entry[-1].image;resident[id(image)] = image
        return dict(active=self.active,tile_builds=self.tile_builds,cached_tiles=cached_tiles,
                    allocation_fallback=getattr(self.owner,'layer_allocation_failed',False),
                    cpu_tile_cache_bytes=cache_bytes,resident_image_bytes=sum(i.sizeInBytes() for i in resident.values()),
                    tile_build_ms=self.tile_build_ms[-256:],sync_ms=self.sync_ms[-2048:])
