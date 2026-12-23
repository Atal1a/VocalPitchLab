import QtQuick
import QtQuick.Window
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Dialogs
import QtQuick.Effects
import VocalPitch 1.0

ApplicationWindow {
    id: win
    width: 1380; height: 900; minimumWidth: 1060; minimumHeight: 720
    visible: true; title: "VocalPitchLab"; color: Theme.background
    property var s: backend.state
    header: Rectangle {
        objectName: "saveWarning"
        visible: s.savePending
        height: visible ? 54 : 0
        color: Theme.panel
        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.line }
        RowLayout {
            anchors.fill: parent; anchors.leftMargin: 22; anchors.rightMargin: 22; spacing: 12
            Rectangle { width: 8; height: 8; radius: 4; color: "#d68c24" }
            Text { text: qsTr("曲库未保存"); font.pixelSize: 14; font.bold: true; color: Theme.text }
            Text { Layout.fillWidth: true; text: qsTr("队列已暂停。正在自动重试，保存后将继续分析。"); font.pixelSize: 13; color: Theme.muted }
            AppButton { objectName: "retrySaveButton"; primary: true; text: qsTr("重试保存"); onClicked: backend.retrySave() }
        }
    }
    readonly property bool reduceLoad: s.settings.reduceLoad === true
    property var playback: backend.playback
    onVisibilityChanged: backend.setPresentationVisible(win.visibility !== Window.Minimized && win.visibility !== Window.Hidden)
    property bool managing: false
    readonly property var libraryRows: backend.visibleSongs
    property var selectedSongs: []
    property int selectionAnchor: -1
    onManagingChanged: if (!managing) clearSongSelection()
    property bool loopEditor: false
    property var stemTracks: []
    readonly property var stemLabels: ({
        "vocals": qsTr("人声"), "lead-vocals": qsTr("主唱"), "instrumental": qsTr("伴奏"),
        "backing-vocals": qsTr("和声"), "backing-mix": qsTr("和声与伴奏")
    })
    property real loopViewStart: 0
    property real loopViewEnd: 20
    property bool loopOverview: false
    function pitchLabel(value) {
        const key=Math.round(value)
        const cents=Math.round((value-key)*100)
        return ["C","C#","D","D#","E","F","F#","G","G#","A","A#","B"][((key%12)+12)%12]+(Math.floor(key/12)-1)+(cents ? " " + (cents>0 ? "+" : "") + cents + "¢" : "")
    }
    font.family: "Microsoft YaHei"
    function focusLoop() {
        loopOverview = false
        loopViewStart = Math.max(0, s.loopA - 2)
        loopViewEnd = Math.min(s.duration, s.loopB + 2)
        loopRange.setValues(s.loopA, s.loopB)
    }
    function clearSongSelection() {
        selectedSongs = []
        selectionAnchor = -1
    }
    function chooseSong(index, modifiers) {
        if (managing || (modifiers & Qt.ControlModifier) || (modifiers & Qt.ShiftModifier)) {
            managing = true
            let next = selectedSongs.slice()
            if ((modifiers & Qt.ShiftModifier) && selectionAnchor >= 0) {
                const order = libraryRows.map(row => row.index)
                const start = order.indexOf(selectionAnchor)
                const end = order.indexOf(index)
                for (let i = Math.min(start,end); i <= Math.max(start,end); i++) if (next.indexOf(order[i]) < 0) next.push(order[i])
            } else {
                let p = next.indexOf(index)
                if (p >= 0) next.splice(p,1); else next.push(index)
            }
            selectedSongs = next; selectionAnchor = index
        } else backend.selectSong(index)
    }
    FileDialog {
        id: audioDialog
        property bool stemsOnly: false
        title: stemsOnly ? qsTr("仅导出音轨") : qsTr("导入歌曲")
        currentFolder: backend.inputUrl; fileMode: FileDialog.OpenFiles
        nameFilters: [qsTr("音频或视频 (*.mp3 *.wav *.flac *.m4a *.aac *.ogg *.wma *.aiff *.mp4 *.mov *.m4v)")]
        onAccepted: backend.enqueueBatch(selectedFiles.map(file => file.toString()), stemsOnly)
    }
    FileDialog {
        id: stemDialog; objectName: "stemDialog"
        title: qsTr("保存音轨"); fileMode: FileDialog.SaveFile
        nameFilters: [qsTr("WAV 音频 (*.wav)")]; defaultSuffix: "wav"
        onAccepted: backend.exportStem(selectedFile)
        onRejected: backend.discardStemExport()
    }
    function saveStem(track, jobId = "") {
        if (stemDialog.visible) return
        const file = jobId ? backend.prepareJobStemExport(jobId, track) : backend.prepareStemExport(track)
        if (file.toString().length) {
            stemDialog.selectedFile = file
            stemDialog.open()
        }
    }
    function showJobStems(jobId, button) {
        const tracks = backend.jobStemExportOptions(jobId)
        if (!tracks.length) return
        const point = button.mapToItem(win.contentItem, 0, button.height)
        jobStemMenu.jobId = jobId
        jobStemMenu.tracks = tracks
        jobStemMenu.x = Math.min(point.x, win.width - jobStemMenu.width - 8)
        jobStemMenu.buttonBottom = point.y
        jobStemMenu.buttonTop = point.y - button.height
        jobStemMenu.open()
    }
    component LibraryOption: ItemDelegate {
        id: option
        Layout.fillWidth: true; implicitHeight: 34; padding: 10
        background: Rectangle {
            radius: 8
            color: option.highlighted ? Theme.selected : option.hovered || option.visualFocus ? Theme.hover : "transparent"
        }
        contentItem: RowLayout {
            Text {
                Layout.fillWidth: true; text: option.text; font.pixelSize: 13
                color: option.highlighted ? Theme.accent : Theme.text
            }
            Text { visible: option.highlighted; text: "✓"; font.family: "Segoe UI Symbol"; font.pixelSize: 14; color: Theme.accent }
        }
    }
    component PitchFitOption: ItemDelegate {
        id: fitOption
        required property string detail
        Layout.fillWidth: true; implicitHeight: 48; padding: 10
        highlighted: hovered || visualFocus
        Accessible.description: detail
        background: Rectangle {
            radius: 8; color: fitOption.highlighted ? Theme.selected : "transparent"
        }
        contentItem: ColumnLayout {
            spacing: 1
            Text { text: fitOption.text; font.pixelSize: 13; font.weight: Font.DemiBold; color: fitOption.highlighted ? Theme.accent : Theme.text }
            Text { text: fitOption.detail; font.pixelSize: 11; color: Theme.muted }
        }
    }
    component ModeOption: ItemDelegate {
        id: option
        required property string mode
        required property string detail
        objectName: "mode-" + mode
        Layout.fillWidth: true; implicitHeight: 50; padding: 10
        highlighted: s.defaultSeparation === mode
        onClicked: {
            modeMenu.close()
            backend.setAnalysisMode(mode)
        }
        background: Rectangle {
            radius: 8
            color: option.highlighted ? Theme.selected : option.hovered || option.visualFocus ? Theme.hover : "transparent"
        }
        contentItem: RowLayout {
            ColumnLayout {
                Layout.fillWidth: true; spacing: 1
                Text { text: option.text; font.pixelSize: 13; font.weight: Font.DemiBold; color: option.highlighted ? Theme.accent : Theme.text }
                Text { text: option.detail; font.pixelSize: 11; color: Theme.muted }
            }
            Text { visible: option.highlighted; text: "✓"; font.family: "Segoe UI Symbol"; color: Theme.accent; font.pixelSize: 15 }
        }
    }
    AnalysisPreview {
        id: previewPopup; objectName: "previewPopup"; parent: win.contentItem
        session: backend.preview
        progressLabel: s.previewLabel
        progress: s.previewProgress
        onClosed: backend.closePreview()
    }
    Popup {
        id: jobStemMenu; objectName: "jobStemMenu"; parent: win.contentItem
        property string jobId: ""
        property var tracks: []
        property real buttonTop: 0
        property real buttonBottom: 0
        y: buttonBottom + height <= win.height - 8 ? buttonBottom : buttonTop - height
        padding: 6; width: 146
        background: Rectangle { radius: 12; color: Theme.panel; border.color: Theme.line }
        contentItem: ColumnLayout {
            Repeater {
                model: jobStemMenu.tracks
                AppButton {
                    required property string modelData
                    objectName: "jobExport-" + modelData
                    Layout.fillWidth: true; text: stemLabels[modelData]
                    onClicked: {
                        jobStemMenu.close()
                        Qt.callLater(win.saveStem, modelData, jobStemMenu.jobId)
                    }
                }
            }
        }
    }
    Item {
        id: backdrop; anchors.fill: parent
        Rectangle { anchors.fill: parent; color: Theme.background; Behavior on color { ColorAnimation { duration: Theme.motion ? 180 : 0 } } }
        Rectangle { x: -180; y: -170; width: 520; height: 630; radius: 260; color: Theme.dark ? "#1c3553" : "#dfebfb"; opacity: .24 }
        Rectangle { x: -160; y: win.height-400; width: 420; height: 450; radius: 210; color: Theme.dark ? "#28233f" : "#eee5f6"; opacity: .18 }
    }
    DropArea { anchors.fill: parent; onDropped: function(drop) { if (drop.hasUrls) { backend.enqueueBatch(drop.urls.map(url => url.toString())); drop.acceptProposedAction() } } }
    RowLayout {
        anchors.fill: parent; spacing: 0
        Item {
            Layout.preferredWidth: 226; Layout.fillHeight: true; clip: true
            Loader {
                objectName: "sidebarBlur"
                anchors.fill: parent
                active: !win.reduceLoad
                sourceComponent: Item {
                    ShaderEffectSource {
                        id: glassSource
                        anchors.fill: parent
                        sourceItem: backdrop
                        sourceRect: Qt.rect(0, 0, width, height)
                        visible: false
                    }
                    MultiEffect { anchors.fill: parent; source: glassSource; blurEnabled: true; blurMax: 48; blur: 1; autoPaddingEnabled: false }
                }
            }
            Rectangle { anchors.fill: parent; color: Theme.glass }
            Rectangle { anchors.right: parent.right; height: parent.height; width: 1; color: Theme.line; opacity: .5 }
            ColumnLayout {
                anchors.fill: parent; anchors.margins: 18; spacing: 14
                RowLayout { Layout.topMargin: 16; Layout.bottomMargin: 15; spacing: 9
                    Image { objectName: "brandLogo"; property bool ready: status === Image.Ready; source: "../assets/vocalpitch-logo.svg"; Layout.preferredWidth: 34; Layout.preferredHeight: 34; sourceSize.width: 102; sourceSize.height: 102 }
                    Text { text: "VocalPitchLab"; color: Theme.text; font.pixelSize: 18; font.bold: true; Layout.fillWidth: true; elide: Text.ElideRight }
                }
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; implicitHeight: 36; radius: 10; color: Theme.accent
                        AppButton {
                            objectName: "importButton"; text: qsTr("＋ 导入歌曲"); primary: true
                            anchors.left: parent.left; anchors.right: modeButton.left
                            background: Rectangle { radius: 10; color: parent.hovered || parent.visualFocus ? "#20ffffff" : "transparent" }
                            onClicked: { audioDialog.stemsOnly = false; audioDialog.open() }
                        }
                        Button {
                            id: modeButton; objectName: "modeButton"; anchors.right: parent.right
                            width: 40; height: parent.height; hoverEnabled: true
                            Accessible.name: qsTr("分析模式")
                            ToolTip.visible: hovered && !modeMenu.visible; ToolTip.delay: 450; ToolTip.text: Accessible.name
                            background: Rectangle { radius: 10; color: modeButton.hovered || modeButton.visualFocus || modeMenu.visible ? "#20ffffff" : "transparent" }
                            contentItem: Item {
                                Rectangle { anchors.centerIn: parent; anchors.horizontalCenterOffset: -2; width: 7; height: 1.5; rotation: 45; color: Theme.dark ? "#10263e" : "white" }
                                Rectangle { anchors.centerIn: parent; anchors.horizontalCenterOffset: 2; width: 7; height: 1.5; rotation: -45; color: Theme.dark ? "#10263e" : "white" }
                            }
                            onClicked: modeMenu.visible ? modeMenu.close() : modeMenu.open()
                        }
                        Rectangle { anchors.right: modeButton.left; anchors.verticalCenter: parent.verticalCenter; width: 1; height: 20; color: "#66ffffff" }
                        Popup {
                            id: modeMenu; objectName: "modeMenu"; popupType: Popup.Item
                            x: -4; y: parent.height + 7; width: 212; padding: 7; focus: true
                            closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
                            background: Rectangle { radius: 13; color: Theme.panel; border.color: Theme.line }
                            contentItem: ColumnLayout {
                                spacing: 2
                                Text { text: qsTr("分析模式"); Layout.leftMargin: 10; Layout.topMargin: 4; Layout.bottomMargin: 3; font.pixelSize: 11; color: Theme.muted }
                                ModeOption { mode: "original"; text: qsTr("快速"); detail: qsTr("适合清唱录音") }
                                ModeOption { mode: "mel_roformer"; text: qsTr("标准"); detail: qsTr("分离人声") }
                                ModeOption { mode: "mel_bs"; text: qsTr("精细"); detail: qsTr("分离人声及和声") }
                                Rectangle { Layout.fillWidth: true; Layout.leftMargin: 8; Layout.rightMargin: 8; implicitHeight: 1; color: Theme.line }
                                ItemDelegate {
                                    id: customMode; objectName: "mode-custom"
                                    Layout.fillWidth: true; implicitHeight: 35; padding: 10
                                    highlighted: s.defaultSeparation === "bs_only"
                                    background: Rectangle { radius: 8; color: customMode.highlighted ? Theme.selected : customMode.hovered || customMode.visualFocus ? Theme.hover : "transparent" }
                                    contentItem: Text {
                                        text: customMode.highlighted ? qsTr("自定义：仅分离和声…") : qsTr("自定义分离设置…")
                                        verticalAlignment: Text.AlignVCenter; font.pixelSize: 12; color: customMode.highlighted ? Theme.accent : Theme.text
                                    }
                                    onClicked: {
                                        modeMenu.close()
                                        settingsPopup.open()
                                        Qt.callLater(function() {
                                            settingsScroll.contentItem.contentY = Math.min(separationCard.y, Math.max(0, settingsScroll.contentHeight - settingsScroll.availableHeight))
                                        })
                                    }
                                }
                            }
                        }
                    }
                    AppButton { objectName: "importStemsButton"; text: qsTr("仅导出音轨"); Layout.fillWidth: true; implicitHeight: 28; enabled: s.canImportStems; onClicked: { audioDialog.stemsOnly = true; audioDialog.open() } }
                }
                ColumnLayout {
                    Layout.topMargin: 10; Layout.fillWidth: true; spacing: 7
                    RowLayout {
                        Text { text: qsTr("歌曲库"); color: Theme.muted; font.pixelSize: 12; Layout.fillWidth: true }
                        AppButton { objectName: "manageButton"; implicitHeight: 30; text: managing ? qsTr("完成") : qsTr("批量管理"); onClicked: managing = !managing }
                    }
                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        TextField {
                            id: songSearch; objectName: "songSearch"
                            Layout.fillWidth: true; Layout.minimumWidth: 0; implicitHeight: 34
                            placeholderText: qsTr("搜索歌名或歌手"); Accessible.name: placeholderText
                            color: Theme.text; placeholderTextColor: Theme.muted
                            font.pixelSize: 12; selectByMouse: true
                            leftPadding: 33; rightPadding: clearSearch.visible ? 27 : 8
                            background: Rectangle {
                                color: Theme.panel; radius: 9; border.color: songSearch.activeFocus ? Theme.accent : Theme.line
                            }
                            Item {
                                x: 11; width: 15; height: 15; anchors.verticalCenter: parent.verticalCenter
                                Rectangle { width: 11; height: 11; radius: 6; color: "transparent"; border.width: 1.5; border.color: Theme.muted }
                                Rectangle { x: 8; y: 10.6; width: 6.4; height: 1.5; radius: 1; rotation: 45; color: Theme.muted }
                            }
                            Button {
                                id: clearSearch; objectName: "clearSongSearch"; visible: songSearch.length > 0
                                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                width: 26; height: 30; padding: 0; Accessible.name: qsTr("清空搜索")
                                background: Item {}
                                contentItem: Text {
                                    text: "×"; color: clearSearch.hovered ? Theme.accent : Theme.muted; font.pixelSize: 16
                                    horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                                }
                                onClicked: { songSearch.clear(); songList.forceActiveFocus() }
                            }
                            onTextChanged: { clearSongSelection(); backend.searchLibrary(text) }
                            onAccepted: songList.forceActiveFocus()
                            Keys.onEscapePressed: { clear(); songList.forceActiveFocus() }
                        }
                        Button {
                            id: librarySortButton; objectName: "librarySortButton"
                            Layout.preferredWidth: 34; implicitHeight: 34; padding: 0
                            Accessible.name: qsTr("排序方式")
                            ToolTip.visible: hovered && !librarySortMenu.visible; ToolTip.delay: 500; ToolTip.text: Accessible.name
                            background: Rectangle {
                                radius: 9; border.color: librarySortMenu.visible || librarySortButton.visualFocus ? Theme.accent : Theme.line
                                color: librarySortMenu.visible ? Theme.selected : librarySortButton.hovered ? Theme.hover : Theme.panel
                            }
                            contentItem: Item {
                                Column {
                                    anchors.centerIn: parent; spacing: 3
                                    Repeater {
                                        model: [16, 11, 6]
                                        Rectangle { required property int modelData; width: modelData; height: 1.6; radius: 1; color: Theme.accent }
                                    }
                                }
                            }
                            onClicked: librarySortMenu.visible ? librarySortMenu.close() : librarySortMenu.open()
                            Popup {
                                id: librarySortMenu; objectName: "librarySortMenu"; popupType: Popup.Item
                                x: parent.width + 10; y: -4; width: 166; padding: 7; focus: true
                                closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
                                readonly property string order: s.settings.librarySort
                                readonly property bool descending: s.settings.libraryDescending
                                function sortBy(key) {
                                    choose(key, key === order ? descending : key === "import")
                                }
                                function choose(key, reverse) {
                                    backend.sortLibrary(key, reverse)
                                    close()
                                }
                                background: Rectangle { radius: 13; color: Theme.panel; border.color: Theme.line }
                                contentItem: ColumnLayout {
                                    spacing: 2
                                    Text { text: qsTr("排序方式"); Layout.leftMargin: 9; Layout.topMargin: 2; Layout.bottomMargin: 3; font.pixelSize: 11; color: Theme.muted }
                                    LibraryOption {
                                        objectName: "sortByImport"; text: qsTr("导入时间"); highlighted: librarySortMenu.order === "import"
                                        onClicked: librarySortMenu.sortBy("import")
                                    }
                                    LibraryOption {
                                        objectName: "sortByName"; text: qsTr("歌曲名称"); highlighted: librarySortMenu.order === "name"
                                        onClicked: librarySortMenu.sortBy("name")
                                    }
                                    LibraryOption {
                                        objectName: "sortByDuration"; text: qsTr("歌曲时长"); highlighted: librarySortMenu.order === "duration"
                                        onClicked: librarySortMenu.sortBy("duration")
                                    }
                                    Rectangle { Layout.fillWidth: true; Layout.margins: 5; implicitHeight: 1; color: Theme.line }
                                    LibraryOption {
                                        objectName: "sortFirst"
                                        text: librarySortMenu.order === "import" ? qsTr("从新到旧") : librarySortMenu.order === "name" ? qsTr("名称升序") : qsTr("从短到长")
                                        highlighted: librarySortMenu.descending === (librarySortMenu.order === "import")
                                        onClicked: librarySortMenu.choose(librarySortMenu.order, librarySortMenu.order === "import")
                                    }
                                    LibraryOption {
                                        objectName: "sortLast"
                                        text: librarySortMenu.order === "import" ? qsTr("从旧到新") : librarySortMenu.order === "name" ? qsTr("名称降序") : qsTr("从长到短")
                                        highlighted: librarySortMenu.descending !== (librarySortMenu.order === "import")
                                        onClicked: librarySortMenu.choose(librarySortMenu.order, librarySortMenu.order !== "import")
                                    }
                                }
                            }
                        }
                    }
                }
                RowLayout { visible: managing
                    AppButton { objectName: "selectVisibleSongs"; text: qsTr("全选"); enabled: libraryRows.length > 0; onClicked: selectedSongs = libraryRows.map(row => row.index) }
                    AppButton { objectName: "deleteButton"; text: qsTr("移除 %1").arg(selectedSongs.length); enabled: selectedSongs.length > 0; tip: qsTr("只移出歌曲库，保留原文件"); onClicked: backend.deleteSongs(selectedSongs) }
                }
                Item {
                    id: songListFrame; Layout.fillWidth: true; Layout.fillHeight: true
                    Text {
                        objectName: "noSongMatches"; anchors.centerIn: parent; color: Theme.muted; font.pixelSize: 12
                        visible: songSearch.text.trim().length > 0 && libraryRows.length === 0; text: qsTr("没有匹配的歌曲")
                    }
                    ListView {
                        id: songList; objectName: "songList"; anchors.fill: parent; clip: true; spacing: 6; model: win.libraryRows
                        boundsBehavior: Flickable.StopAtBounds
                        delegate: Rectangle {
                            id: songRow
                            required property var modelData
                            objectName: "songRow" + modelData.index
                            property bool current: s.selected === modelData.index
                            property bool chosen: managing && selectedSongs.indexOf(modelData.index)>=0
                            property bool hovered: songHover.hovered || songMouse.containsMouse
                            width: ListView.view.width; height: 64; radius: 12
                            color: (chosen || current) ? (hovered ? Theme.songSelectedHover : Theme.songSelected) : (hovered ? Theme.songHover : "transparent")
                            border.color: hovered ? Theme.songHoverBorder : "transparent"; border.width: 1
                            Rectangle { visible: songRow.current; anchors.left: parent.left; anchors.leftMargin: 1; anchors.verticalCenter: parent.verticalCenter; width: 3; height: 24; radius: 1.5; color: Theme.accent }
                            Rectangle { visible: managing; x: 9; anchors.verticalCenter: parent.verticalCenter; width: 13; height: 13; radius: 4; color: selectedSongs.indexOf(modelData.index)>=0 ? Theme.accent : "transparent"; border.color: Theme.muted }
                            Column { anchors.left: parent.left; anchors.leftMargin: managing ? 31 : 12; anchors.right: parent.right; anchors.rightMargin: 12; anchors.verticalCenter: parent.verticalCenter; spacing: 5
                                Text { width: parent.width; text: modelData.name; elide: Text.ElideRight; color: Theme.text; font.pixelSize: 14; font.bold: s.selected === modelData.index }
                                Text { text: modelData.duration; color: Theme.muted; font.pixelSize: 11 }
                            }
                            HoverHandler { id: songHover; cursorShape: Qt.PointingHandCursor }
                            MouseArea { id: songMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; acceptedButtons: Qt.LeftButton | Qt.RightButton
                                onClicked: function(mouse) {
                                    songList.forceActiveFocus()
                                    if (mouse.button === Qt.RightButton) { let p=songRow.mapToItem(win.contentItem,mouse.x,mouse.y); songContext.targetIndex=modelData.index; songContext.x=p.x; songContext.y=p.y; songContext.open() }
                                    else chooseSong(modelData.index,mouse.modifiers)
                                }
                            }
                        }
                        ScrollBar.vertical: ScrollBar {
                            objectName: "songScrollBar"; parent: songListFrame
                            x: songList.x + songList.width + 6; y: songList.y; width: 6; height: songList.height
                            visible: songList.contentHeight > songList.height
                            contentItem: Rectangle { implicitWidth: 4; radius: 2; color: Theme.muted; opacity: .5 }
                        }
                    }
                }
                TaskQueue {
                    Layout.fillWidth: true; s: win.s
                    onExportRequested: (key, button) => win.showJobStems(key, button)
                }
                AppButton { objectName: "undoDeleteButton"; visible: managing && s.canUndo; text: qsTr("撤销移除"); Layout.fillWidth: true; onClicked: { backend.undoDelete(); clearSongSelection() } }
                AppButton { objectName: "settingsButton"; text: qsTr("设置"); Layout.fillWidth: true; onClicked: settingsPopup.open() }
            }
        }
        ColumnLayout {
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.margins: 24; spacing: 18
            RowLayout {
                Layout.topMargin: 7; Layout.bottomMargin: 5
                Item {
                    Layout.fillWidth: true; implicitHeight: 82
                    Text {
                        id: currentTitle; anchors.verticalCenter: parent.verticalCenter; width: parent.width
                        text: s.loaded ? s.title : qsTr("歌曲库"); color: Theme.text
                        font.pixelSize: 27; font.bold: true; elide: Text.ElideRight
                    }
                    RowLayout {
                        anchors.top: currentTitle.bottom; width: Math.min(implicitWidth, parent.width); spacing: 10
                        visible: toastTimer.running && s.canOpenResult
                        Text {
                            text: s.message; textFormat: Text.PlainText; Layout.fillWidth: true
                            elide: Text.ElideMiddle; color: Theme.muted; font.pixelSize: 12
                        }
                        AppButton {
                            objectName: "openCompletedSong"; text: qsTr("打开"); implicitHeight: 26
                            onClicked: { toastTimer.stop(); backend.openCompletedSong() }
                        }
                    }
                }
                Rectangle {
                    objectName: "viewControlsPanel"
                    Layout.preferredWidth: 452; implicitHeight: 82; radius: 15
                    gradient: Gradient {
                        GradientStop { position: 0; color: Theme.dark ? "#ed303238" : "#faffffff" }
                        GradientStop { position: 1; color: Theme.dark ? "#ed26282d" : "#eaf7f8fa" }
                    }
                    border.color: Theme.dark ? "#474a51" : "#e0e3e9"; border.width: .7
                    ColumnLayout {
                        anchors.fill: parent; anchors.margins: 6; spacing: 2
                        RowLayout {
                            spacing: 2
                            ViewControl { objectName: "timeControl"; enabled: s.loaded; label: qsTr("时间"); valueText: s.span===0 ? qsTr("整首") : qsTr("%1 秒").arg(Number(s.span.toFixed(1))); onAdjusted: function(steps) { backend.adjustView("time",steps) } }
                            Rectangle { implicitWidth: 1; implicitHeight: 24; color: Theme.line }
                        ViewControl { objectName: "pitchWidthControl"; enabled: s.loaded; label: qsTr("音域跨度"); valueText: Math.abs((s.high-s.low)%12)<.001 ? qsTr("%1 八度").arg(Math.round((s.high-s.low)/12)) : qsTr("%1 半音").arg(Number((s.high-s.low).toFixed(1))); onAdjusted: function(steps) { backend.adjustView("width",steps) } }
                            Rectangle { implicitWidth: 1; implicitHeight: 24; color: Theme.line }
                        ViewControl { objectName: "pitchCenterControl"; enabled: s.loaded; label: qsTr("音域中心"); valueText: win.pitchLabel((s.low+s.high)/2); onAdjusted: function(steps) { backend.adjustView("center",steps) } }
                            Rectangle { implicitWidth: 1; implicitHeight: 24; color: Theme.line }
                        ViewControl { objectName: "tempoControl"; enabled: s.loaded; label: qsTr("曲速"); valueText: s.bpm > 0 ? (s.bpmEstimated ? qsTr("%1 BPM · 估算").arg(Number(s.bpm.toFixed(1))) : qsTr("%1 BPM").arg(Number(s.bpm.toFixed(1)))) : "—"; onAdjusted: function(steps) { backend.setBpm(s.bpm + steps) } }
                        }
                        RowLayout {
                            Layout.fillWidth: true; Layout.leftMargin: 6; Layout.rightMargin: 8
                            Button {
                                objectName: "overviewButton"; enabled: s.loaded; text: qsTr("整首"); implicitWidth: Math.max(48, contentItem.implicitWidth + 12); implicitHeight: 22; hoverEnabled: true
                                onClicked: backend.toggleOverview()
                                ToolTip.visible: hovered; ToolTip.delay: 650; ToolTip.text: s.span===0 ? qsTr("恢复时间跨度") : qsTr("显示整首")
                                contentItem: Text { text: parent.text; color: s.span===0 ? Theme.accent : Theme.muted; font.pixelSize: 10; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                                background: Rectangle { radius: 6; color: s.span===0 ? Theme.selected : parent.hovered ? Theme.hover : "transparent"; Behavior on color { ColorAnimation { duration: 140 } } }
                            }
                            Item { Layout.fillWidth: true }
                            AppButton {
                                objectName: "pitchFitButton"; enabled: s.loaded; implicitHeight: 23
                                text: qsTr("音域适配")
                                leftPadding: 9; rightPadding: 23; implicitWidth: contentItem.implicitWidth + leftPadding + rightPadding
                                Item {
                                    anchors.right: parent.right; anchors.rightMargin: 9; anchors.verticalCenter: parent.verticalCenter; width: 10; height: 6
                                    Rectangle { anchors.centerIn: parent; anchors.horizontalCenterOffset: -2; width: 7; height: 1.5; rotation: 45; color: Theme.text }
                                    Rectangle { anchors.centerIn: parent; anchors.horizontalCenterOffset: 2; width: 7; height: 1.5; rotation: -45; color: Theme.text }
                                }
                                Accessible.name: qsTr("音域适配")
                                onClicked: pitchFitMenu.visible ? pitchFitMenu.close() : pitchFitMenu.open()
                                Popup {
                                    id: pitchFitMenu; objectName: "pitchFitMenu"; popupType: Popup.Item
                                    x: parent.width-width; y: parent.height+7; padding: 6; focus: true
                                    width: Math.max(174, contentItem.implicitWidth+12)
                                    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
                                    background: Rectangle { color: Theme.panel; border.color: Theme.line; radius: 12 }
                                    contentItem: ColumnLayout {
                                        spacing: 2
                                        PitchFitOption {
                                            objectName: "adaptPitchButton"; text: qsTr("自适应"); detail: qsTr("聚焦常用音区")
                                            onClicked: { pitchFitMenu.close(); backend.adaptPitchRange() }
                                        }
                                        PitchFitOption {
                                            objectName: "fullPitchButton"; text: qsTr("全音域"); detail: qsTr("包含全曲最高和最低音")
                                            onClicked: { pitchFitMenu.close(); backend.fitFullPitchRange() }
                                        }
                                    }
                                }
                            }
                            Text { text: s.loaded ? win.pitchLabel(s.low)+" – "+win.pitchLabel(s.high) : "—"; color: Theme.muted; font.pixelSize: 10 }
                        }
                    }
                }
            }
            Rectangle {
                id: analysisCard
                objectName: "analysisCard"; visible: s.running || s.jobQueued || s.canRetry || s.jobStemsOnly
                Layout.fillWidth: true; implicitHeight: 96
                color: Theme.panel; radius: 16; border.color: Theme.line; border.width: .6
                readonly property bool compact: width < 900
                RowLayout {
                    anchors.fill: parent; anchors.leftMargin: 21; anchors.rightMargin: 18
                    spacing: analysisCard.compact ? 12 : 17
                    Item {
                        visible: s.running
                        Layout.preferredWidth: 60; Layout.preferredHeight: 60
                        Canvas {
                            id: progressRing; objectName: "analysisProgressFill"; anchors.fill: parent
                            readonly property real progress: Math.max(0, Math.min(1, s.jobProgress / 100))
                            readonly property color track: Theme.dark ? Theme.line : "#e7eef7"
                            readonly property color accent: Theme.accent
                            onProgressChanged: requestPaint()
                            onTrackChanged: requestPaint()
                            onAccentChanged: requestPaint()
                            onVisibleChanged: if (visible) requestPaint()
                            onPaint: {
                                const ctx = getContext("2d")
                                ctx.reset()
                                ctx.lineWidth = 5
                                ctx.lineCap = "round"
                                ctx.strokeStyle = track
                                ctx.beginPath()
                                ctx.arc(30, 30, 26, 0, 2 * Math.PI)
                                ctx.stroke()
                                if (progress > 0) {
                                    ctx.strokeStyle = accent
                                    ctx.beginPath()
                                    ctx.arc(30, 30, 26, -Math.PI / 2, -Math.PI / 2 + 2 * Math.PI * progress)
                                    ctx.stroke()
                                }
                            }
                        }
                        Text {
                            anchors.centerIn: parent; text: Math.round(progressRing.progress * 100) + "%"
                            font.pixelSize: 16; font.family: "Segoe UI"; font.weight: Font.DemiBold; color: Theme.text
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.maximumWidth: Infinity; spacing: 7
                        RowLayout {
                            Layout.fillWidth: true; Layout.maximumWidth: implicitWidth; Layout.alignment: Qt.AlignLeft; spacing: 10
                            Text {
                                objectName: "analysisJobName"; text: s.jobName; textFormat: Text.PlainText
                                Layout.fillWidth: true; elide: Text.ElideRight; color: Theme.text
                                font.pixelSize: 15; font.weight: Font.DemiBold
                                HoverHandler { id: jobNameHover }
                                ToolTip.visible: truncated && jobNameHover.hovered
                                ToolTip.text: s.jobName
                                ToolTip.delay: 400
                            }
                            Rectangle {
                                visible: s.running && s.jobDevice.length > 0
                                implicitWidth: deviceLabel.implicitWidth + 16; implicitHeight: 19; radius: 5; color: Theme.control
                                Text {
                                    id: deviceLabel; objectName: "analysisDevice"; anchors.centerIn: parent
                                    text: s.jobDevice; color: Theme.muted; font.family: "Segoe UI"
                                    font.pixelSize: 11; font.weight: Font.DemiBold
                                }
                                HoverHandler { id: deviceHover }
                                ToolTip.visible: deviceHover.hovered
                                ToolTip.text: s.jobText
                                ToolTip.delay: 400
                            }
                        }
                        RowLayout {
                            Layout.fillWidth: true; Layout.maximumWidth: implicitWidth; Layout.alignment: Qt.AlignLeft; spacing: 10
                            Text {
                                objectName: "analysisJobStatus"; text: s.jobMessage; font.pixelSize: 12
                                color: s.running ? Theme.accent : Theme.muted; Layout.fillWidth: true; elide: Text.ElideRight
                                HoverHandler { id: jobStatusHover }
                                ToolTip.visible: jobStatusHover.hovered
                                ToolTip.text: s.jobText
                                ToolTip.delay: 400
                            }
                            Text {
                                objectName: "analysisSegments"; visible: text.length > 0; text: s.jobSegments
                                font.pixelSize: 12; color: Theme.muted
                            }
                        }
                    }
                    Text {
                        visible: s.jobQueued || s.canRetry; text: s.jobQueued ? qsTr("排队中") : qsTr("待重试")
                        font.pixelSize: 12; color: Theme.muted
                    }
                    RowLayout {
                        visible: s.running; Layout.fillWidth: false; spacing: analysisCard.compact ? 14 : 32
                        Layout.rightMargin: analysisCard.compact ? 0 : 26
                        ColumnLayout {
                            spacing: 2
                            Text { text: qsTr("已用时间"); font.pixelSize: 11; color: Theme.muted }
                            Text {
                                objectName: "analysisElapsed"; text: s.jobElapsed
                                font.pixelSize: 19; font.family: "Segoe UI"; font.weight: Font.DemiBold; color: Theme.text
                            }
                        }
                        Rectangle { implicitWidth: 1; implicitHeight: 32; color: Theme.line }
                        ColumnLayout {
                            spacing: 2
                            Text { text: qsTr("本阶段剩余"); font.pixelSize: 11; color: Theme.muted }
                            RowLayout {
                                spacing: 4
                                Text {
                                    visible: s.jobStageEta.length > 0; text: qsTr("约"); font.pixelSize: 12
                                    color: Theme.muted; Layout.alignment: Qt.AlignBaseline
                                }
                                Text {
                                    objectName: "analysisStageEta"; text: s.jobStageEta || "—"
                                    font.pixelSize: 19; font.family: "Segoe UI"; font.weight: Font.DemiBold
                                    color: Theme.text; Layout.alignment: Qt.AlignBaseline
                                }
                            }
                        }
                    }
                    GridLayout {
                        columns: analysisCard.compact && s.canPreview && s.jobStemsReady ? 2 : 4
                        columnSpacing: 8; rowSpacing: 6; Layout.fillWidth: false
                        AppButton {
                            objectName: "previewButton"; text: qsTr("预览"); primary: true; visible: s.canPreview
                            onClicked: if (backend.openPreview(s.jobId)) previewPopup.open()
                        }
                        AppButton { id: jobExport; objectName: "analysisJobExport"; visible: s.jobStemsReady; enabled: !s.exportingStem; text: qsTr("导出音轨"); onClicked: win.showJobStems(s.jobId, jobExport) }
                        AppButton { objectName: "analyzeReadyJob"; visible: s.jobStemsOnly; text: qsTr("完整分析"); onClicked: backend.analyzeReadyJob(s.jobId) }
                        AppButton { visible: s.running; Layout.fillWidth: true; text: qsTr("取消"); onClicked: backend.cancel() }
                        AppButton { visible: s.canRetry; text: qsTr("重试"); onClicked: backend.retry() }
                        AppButton { objectName: "removeDisplayedJob"; Layout.fillWidth: true; text: qsTr("删除"); tip: s.running ? qsTr("取消分析并删除任务") : qsTr("删除任务记录"); onClicked: backend.removeDisplayedJob() }
                    }
                }
            }
            Item {
                Layout.fillWidth: true; Layout.fillHeight: true
                Rectangle {
                    id: chartPanel; anchors.fill: parent; radius: 18; color: Theme.panel; border.color: Theme.line; border.width: .5
                    layer.enabled: !win.reduceLoad
                    layer.effect: MultiEffect { shadowEnabled: true; shadowColor: Theme.dark ? "#24000000" : "#10000000"; shadowVerticalOffset: 4; shadowBlur: .35 }
                }
                PitchView { objectName: "pitchView"; controller: backend; anchors.fill: parent; anchors.margins: 18; visible: s.loaded }
                Column { visible: !s.loaded; anchors.centerIn: parent; spacing: 18
                    Text { text: qsTr("拖入一首歌"); font.pixelSize: 27; font.bold: true; color: Theme.text }
                    AppButton { text: qsTr("选择音频或视频"); primary: true; onClicked: { audioDialog.stemsOnly = false; audioDialog.open() } }
                }
            }
            Rectangle {
                Layout.fillWidth: true; implicitHeight: (loopEditor && s.loaded ? 202 : 114) + (stemOptions.visible ? 46 : 0); radius: 18; color: Theme.dark ? "#ef24262b" : "#edffffff"; border.color: Theme.line; border.width: .5
                Behavior on implicitHeight { NumberAnimation { duration: Theme.motion ? 170 : 0; easing.type: Easing.OutCubic } }
                ColumnLayout { anchors.fill: parent; anchors.margins: 18; spacing: 10; enabled: s.loaded
                    RowLayout {
                        AppButton { objectName: "playButton"; text: s.playing ? qsTr("暂停") : qsTr("播放"); primary: true; tip: qsTr("空格"); onClicked: backend.togglePlay() }
                        AppButton { text: "−5s"; onClicked: backend.seek(playback.position - 5) }
                        AppButton { text: "+5s"; onClicked: backend.seek(playback.position + 5) }
                        TrackSlider { id: seekBar; objectName: "seekBar"; Layout.fillWidth: true; from: 0; to: s.duration; value: playback.position; onMoved: backend.seek(value)
                            HoverHandler { id: seekHover }
                            readonly property real previewFraction: Math.max(0, Math.min(1, (seekHover.point.position.x - leftPadding - handle.width / 2) / Math.max(1, availableWidth - handle.width)))
                            readonly property real previewSeconds: from + previewFraction * (to - from)
                            ToolTip {
                                id: seekPreview
                                objectName: "seekPreview"
                                visible: seekHover.hovered && s.loaded && seekBar.to > 0
                                x: Math.max(0, Math.min(seekBar.width - width, seekHover.point.position.x - width / 2))
                                y: -height - 6
                                text: {
                                    const seconds = Math.floor(seekBar.previewSeconds)
                                    return Math.floor(seconds / 60).toString().padStart(2, "0") + ":" + (seconds % 60).toString().padStart(2, "0")
                                }
                                contentItem: Text { text: seekPreview.text; color: Theme.text; font.pixelSize: 12 }
                                background: Rectangle { radius: 8; color: Theme.panel; border.color: Theme.line }
                            }
                            WheelHandler { onWheel: function(event) { backend.wheel(event.angleDelta.y / 120, event.modifiers); event.accepted = true } }
                        }
                        Text { text: playback.time + " / " + s.total; color: Theme.muted; font.pixelSize: 12 }
                    }
                    RowLayout {
                        AppButton { objectName: "audioSourceChoice"; enabled: s.activeSeparation !== "original"; text: s.source === "vocals" ? qsTr("分离人声") : qsTr("原曲"); onClicked: backend.setSource(s.source === "vocals" ? "original" : "vocals") }
                        AppButton {
                            id: songHarmony; objectName: "songHarmonyChoice"
                            enabled: s.loaded && !s.songSeparationBusy
                            text: s.songSeparationBusy ? qsTr("和声分离 · 处理中") : (s.harmonySeparated ? qsTr("和声分离：开") : qsTr("和声分离：关"))
                            onClicked: backend.setSongHarmony(!s.harmonySeparated)
                        }
                        AppButton {
                            id: exportButton; objectName: "stemExportButton"
                            text: s.exportingStem ? qsTr("正在导出…") : qsTr("导出音轨")
                            enabled: s.loaded && s.activeSeparation !== "original" && !s.exportingStem
                            primary: stemOptions.visible
                            onClicked: stemTracks = stemTracks.length ? [] : backend.stemExportOptions()
                        }
                        AppButton { objectName: "loopButton"; text: s.loop ? qsTr("循环中") : qsTr("循环"); primary: s.loop; onClicked: { if (!loopEditor) { backend.prepareLoop(); focusLoop() } loopEditor = !loopEditor } }
                        Item { Layout.fillWidth: true }
                        AppButton { objectName: "muteButton"; text: s.muted ? qsTr("静音") : qsTr("音量"); onClicked: backend.toggleMute() }
                        TrackSlider { objectName: "volumeBar"; Layout.preferredWidth: 110; from: 0; to: 1; value: s.muted ? 0 : s.volume; onMoved: backend.setVolume(value); onPressedChanged: if (!pressed) backend.flushVolume() }
                        Text { text: s.muted ? "0%" : Math.round(s.volume * 100) + "%"; color: Theme.muted; font.pixelSize: 11; Layout.preferredWidth: 32 }
                    }
                    RowLayout {
                        id: stemOptions; objectName: "stemExportOptions"
                        visible: s.loaded && stemTracks.length > 0
                        Repeater {
                            model: stemTracks
                            delegate: AppButton {
                                required property string modelData
                                objectName: "export-" + modelData
                                text: stemLabels[modelData]
                                enabled: !s.exportingStem
                                onClicked: Qt.callLater(win.saveStem, modelData)
                            }
                        }
                        Item { Layout.fillWidth: true }
                    }
                    ColumnLayout {
                        visible: loopEditor && s.loaded; Layout.fillWidth: true; spacing: 4
                        RowLayout {
                            AppButton { text: "A  " + s.loopAText; tip: qsTr("将当前位置设为循环起点"); onClicked: { backend.markLoop("a"); focusLoop() } }
                            AppButton { text: "B  " + s.loopBText; tip: qsTr("将当前位置设为循环终点"); onClicked: { backend.markLoop("b"); focusLoop() } }
                            Item { Layout.fillWidth: true }
                            AppButton { text: loopOverview ? qsTr("精调") : qsTr("整首范围"); tip: qsTr("精调模式放大 A–B 附近，方便拖动边界"); onClicked: { if (loopOverview) focusLoop(); else { loopOverview=true; loopViewStart=0; loopViewEnd=s.duration; loopRange.setValues(s.loopA,s.loopB) } } }
                            AppButton { objectName: "loopToggle"; text: s.loop ? qsTr("停止循环") : qsTr("开始循环"); primary: s.loop; onClicked: backend.setLoop(!s.loop) }
                        }
                        RangeSlider {
                            id: loopRange; objectName: "loopRange"; Layout.fillWidth: true; from: loopViewStart; to: Math.max(loopViewStart+.25,loopViewEnd); first.value: s.loopA; second.value: s.loopB; stepSize: .05; snapMode: RangeSlider.SnapOnRelease
                            first.onMoved: backend.setLoopRange(first.value,second.value)
                            second.onMoved: backend.setLoopRange(first.value,second.value)
                            background: Rectangle { x: loopRange.leftPadding; y: loopRange.topPadding + loopRange.availableHeight/2 - 2; width: loopRange.availableWidth; height: 4; radius: 2; color: Theme.line
                                Rectangle { x: loopRange.first.visualPosition * parent.width; width: (loopRange.second.visualPosition-loopRange.first.visualPosition)*parent.width; height: 4; radius: 2; color: Theme.accent }
                            }
                            first.handle: Rectangle { objectName: "loopStartHandle"; x: loopRange.leftPadding + loopRange.first.visualPosition*(loopRange.availableWidth-width); y: loopRange.topPadding+loopRange.availableHeight/2-height/2; width: 17; height: 22; radius: 6; color: Theme.accent; Text { anchors.centerIn: parent; text: "A"; font.pixelSize: 10; color: Theme.dark ? "#10263e" : "white" } }
                            second.handle: Rectangle { objectName: "loopEndHandle"; x: loopRange.leftPadding + loopRange.second.visualPosition*(loopRange.availableWidth-width); y: loopRange.topPadding+loopRange.availableHeight/2-height/2; width: 17; height: 22; radius: 6; color: Theme.accent; Text { anchors.centerIn: parent; text: "B"; font.pixelSize: 10; color: Theme.dark ? "#10263e" : "white" } }
                        }
                    }
                }
            }
        }
    }
    CacheManager {
        id: cacheManager; objectName: "cacheManager"
        onClosed: { backend.closeCache(); settingsPopup.open() }
    }
    Popup {
        id: settingsPopup; objectName: "settingsPopup"; anchors.centerIn: parent; width: 530; height: Math.min(650,win.height-40); padding: 24; modal: true; popupType: Popup.Item
        background: Rectangle { radius: 24; color: Theme.panel; border.color: Theme.line
            layer.enabled: !win.reduceLoad
            layer.effect: MultiEffect { shadowEnabled: true; shadowColor: "#40071122"; shadowVerticalOffset: 12; shadowBlur: .7 }
            Rectangle { anchors.fill: parent; anchors.margins: 1; radius: 23; color: "transparent"; border.color: Theme.dark ? "#18ffffff" : "#ddffffff" }
        }
        Overlay.modal: Rectangle { color: Theme.dark ? "#88060b13" : "#330f213b" }
        onAboutToShow: { opacity = 1; scale = 1 }
        enter: Transition { NumberAnimation { property: "scale"; from: .97; to: 1; duration: 190; easing.type: Easing.OutCubic } }
        ColumnLayout { anchors.fill: parent; spacing: 16
            RowLayout {
                Text { text: qsTr("设置"); color: Theme.text; font.pixelSize: 24; font.bold: true; Layout.fillWidth: true }
                AppButton {
                    objectName: "cacheManagerButton"; text: qsTr("缓存空间")
                    onClicked: { settingsPopup.close(); cacheManager.open() }
                }
                AppButton { objectName: "closeSettings"; text: qsTr("完成"); onClicked: settingsPopup.close() }
            }
            ScrollView {
                id: settingsScroll; objectName: "settingsScroll"; Layout.fillWidth: true; Layout.fillHeight: true; clip: true
                contentWidth: availableWidth; contentHeight: settingsContent.implicitHeight
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                ColumnLayout { id: settingsContent; objectName: "settingsContent"; width: settingsScroll.availableWidth; spacing: 16
                    Rectangle {
                        Layout.fillWidth: true; implicitHeight: languageRow.implicitHeight + 24; radius: 16; color: Theme.control
                        RowLayout {
                            id: languageRow; anchors.fill: parent; anchors.margins: 12
                            Text { text: qsTr("界面语言"); color: Theme.text; font.pixelSize: 13; Layout.fillWidth: true }
                            AppButton { objectName: "chineseLanguage"; text: "简体中文"; primary: s.settings.language === "zh-CN"; onClicked: backend.setting("language", "zh-CN") }
                            AppButton { objectName: "englishLanguage"; text: "English"; primary: s.settings.language === "en"; onClicked: backend.setting("language", "en") }
                        }
                    }
                    Rectangle {
                        Layout.fillWidth: true; implicitHeight: 90; radius: 16; color: Theme.control
                        ColumnLayout { anchors.fill: parent; anchors.margins: 16; spacing: 12
                            Text { text: qsTr("钢琴试听音量"); color: Theme.text; font.pixelSize: 13 }
                            RowLayout { Layout.fillWidth: true
                                TrackSlider { objectName: "pianoVolume"; Layout.fillWidth: true; from: 0; to: 1; value: s.settings.pianoVolume; onMoved: backend.setPianoVolume(value); onPressedChanged: if (!pressed) backend.flushVolume() }
                                Text { text: Math.round(s.settings.pianoVolume*100) + "%"; color: Theme.muted; font.pixelSize: 12; Layout.preferredWidth: 36 }
                            }
                        }
                    }
                    Rectangle {
                        Layout.fillWidth: true; implicitHeight: 78; radius: 16; color: Theme.control
                        SettingRow {
                            objectName: "compatiblePlayback"; anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 16; anchors.topMargin: 8; anchors.bottomMargin: 8
                            title: qsTr("兼容播放"); detail: qsTr("歌曲无声时可开启，重启软件后生效。")
                            checked: s.settings.compatiblePlayback
                            onToggled: function(value) { backend.setting("compatiblePlayback",value) }
                        }
                    }
            Rectangle {
                Layout.fillWidth: true; implicitHeight: appearanceContent.implicitHeight + 28; radius: 16; color: Theme.control
                ColumnLayout { id: appearanceContent; anchors.fill: parent; anchors.margins: 14; spacing: 10
                    Text { text: qsTr("外观"); color: Theme.muted; font.pixelSize: 11 }
                    RowLayout { spacing: 5; Layout.fillWidth: true
                        Repeater { model: [{label:qsTr("随系统"),key:"system"},{label:qsTr("浅色"),key:"light"},{label:qsTr("深色"),key:"dark"}]
                            delegate: AppButton { required property var modelData; Layout.fillWidth: true; text: modelData.label; primary: s.settings.theme === modelData.key; onClicked: backend.setting("theme",modelData.key) }
                        }
                    }
                    Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.line }
                    SettingRow {
                        objectName: "reduceLoad"; Layout.fillWidth: true
                        title: qsTr("降低运行负载")
                        detail: qsTr("关闭界面模糊和阴影，即时生效。")
                        checked: win.reduceLoad
                        onToggled: function(value) { backend.setting("reduceLoad", value) }
                    }
                }
            }
            Rectangle {
                id: separationCard; objectName: "separationCard"
                Layout.fillWidth: true; implicitHeight: separationContent.implicitHeight + 32; radius: 16; color: Theme.control
                ColumnLayout {
                    id: separationContent; anchors.fill: parent; anchors.margins: 16; spacing: 0
                    Text { text: qsTr("音频分离"); color: Theme.muted; font.pixelSize: 11 }
                    SettingRow {
                        objectName: "vocalSeparation"; Layout.fillWidth: true; title: qsTr("人声分离")
                        checked: s.settings.vocalSeparation
                        onToggled: function(value) { backend.setting("vocalSeparation", value) }
                    }
                    Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
                    SettingRow {
                        objectName: "harmonySeparation"; Layout.fillWidth: true; title: qsTr("和声分离")
                        checked: s.settings.separationModel === "mel_bs"
                        onToggled: function(value) { backend.setting("separationModel", value ? "mel_bs" : "mel_roformer") }
                    }
                    Text {
                        objectName: "separationHelp"; Layout.fillWidth: true; wrapMode: Text.WordWrap
                        text: qsTr("此设置用于新导入的歌曲。电脑性能较低时，可关闭两项，直接用原曲分析音高。这样更快，但准确率可能下降。")
                        color: Theme.muted; font.pixelSize: 11; lineHeight: 1.4
                    }
                }
            }
            Rectangle {
                objectName: "rhythmCard"; Layout.fillWidth: true; implicitHeight: rhythmContent.implicitHeight + 28; radius: 16; color: Theme.control
                ColumnLayout { id: rhythmContent; anchors.fill: parent; anchors.margins: 14; spacing: 10
                    Text { text: qsTr("节奏"); color: Theme.muted; font.pixelSize: 11 }
                    RowLayout { spacing: 5; Layout.fillWidth: true
                        Repeater { model: [{label:"4/4",key:4},{label:"3/4",key:3},{label:"6/8",key:6}]
                            delegate: AppButton { required property var modelData; Layout.fillWidth: true; text: modelData.label; primary: s.settings.beatsPerBar === modelData.key; onClicked: backend.setting("beatsPerBar",modelData.key) }
                        }
                    }
                    Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.line }
                    RowLayout { Layout.fillWidth: true
                        Text { text: qsTr("曲速可在顶部控件组调整"); color: Theme.muted; font.pixelSize: 11; Layout.fillWidth: true; wrapMode: Text.WordWrap }
                        AppButton { objectName: "resetTempo"; text: qsTr("恢复自动"); enabled: s.loaded && s.bpmOverridden; onClicked: backend.resetBpm() }
                    }
                    RowLayout { Layout.fillWidth: true
                        Text { text: qsTr("小节起点"); color: Theme.text; font.pixelSize: 13; Layout.fillWidth: true }
                        AppButton { objectName: "barOffsetMinus"; text: "−1"; enabled: s.loaded; onClicked: backend.shiftBarOffset(-1) }
                        Text { text: s.barOffset; color: Theme.muted; font.pixelSize: 12; Layout.preferredWidth: 22; horizontalAlignment: Text.AlignHCenter }
                        AppButton { objectName: "barOffsetPlus"; text: "+1"; enabled: s.loaded; onClicked: backend.shiftBarOffset(1) }
                    }
                }
            }
            Rectangle {
                objectName: "pitchHintsCard"; Layout.fillWidth: true; implicitHeight: pitchHintsContent.implicitHeight + 32; radius: 16; color: Theme.control
                ColumnLayout { id: pitchHintsContent; anchors.fill: parent; anchors.margins: 16; spacing: 0
                    Text { text: qsTr("功能选项"); color: Theme.muted; font.pixelSize: 11 }
                    SettingRow { Layout.fillWidth: true; title: qsTr("主要音符"); checked: s.settings.blocks; onToggled: function(value) { backend.setting("blocks",value) } }
                    Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
                    SettingRow { Layout.fillWidth: true; title: qsTr("细节曲线"); checked: s.settings.curve; onToggled: function(value) { backend.setting("curve",value) } }
                    Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
                    SettingRow { Layout.fillWidth: true; title: qsTr("弱化不可靠曲线"); checked: s.settings.cleanCurve; onToggled: function(value) { backend.setting("cleanCurve",value) } }
                    Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
                    SettingRow { objectName: "hoverToggle"; Layout.fillWidth: true; title: qsTr("悬浮高亮与对齐线"); checked: s.settings.hoverNotes; onToggled: function(value) { backend.setting("hoverNotes",value) } }
                    Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
                    SettingRow { objectName: "liveNotesToggle"; Layout.fillWidth: true; title: qsTr("播放线旁的主音高"); checked: s.settings.liveNotes; onToggled: function(value) { backend.setting("liveNotes",value) } }
                    Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
                    SettingRow { objectName: "liveCurveToggle"; Layout.fillWidth: true; title: qsTr("播放线旁的曲线音高"); checked: s.settings.liveCurve; onToggled: function(value) { backend.setting("liveCurve",value) } }
                }
            }
            Text { objectName: "settingsHelp"; Layout.fillWidth: true; wrapMode: Text.WordWrap; text: qsTr("空格 播放 / 暂停 · 滚轮 定位\n拖动图表 框选循环 · 按住左侧音名 钢琴试听\nShift + 滚轮 上下移动音域\nCtrl + 滚轮 缩放时间 · Alt + 滚轮 缩放音域"); color: Theme.muted; font.pixelSize: 11; lineHeight: 1.5 }
                }
            }
        }
    }
    Rectangle {
        id: toast; anchors.horizontalCenter: parent.horizontalCenter; anchors.bottom: parent.bottom; anchors.bottomMargin: 26; width: Math.min(win.width-80,toastRow.implicitWidth+32); height: 48; radius: 14; color: Theme.panel; border.color: Theme.line; visible: toastTimer.running && !s.canOpenResult; z: 10
        RowLayout { id: toastRow; anchors.centerIn: parent; width: parent.width - 32; spacing: 16
            Text { text: s.message; textFormat: Text.PlainText; Layout.fillWidth: true; elide: Text.ElideMiddle; color: Theme.text; font.pixelSize: 12 }
            AppButton { visible: s.canUndo; text: qsTr("撤销"); onClicked: { backend.undoDelete(); clearSongSelection() } }
        }
        Timer { id: toastTimer; objectName: "toastTimer"; interval: 6500 }
        Component.onCompleted: if (s.feedbackId && s.message.length) toastTimer.start()
        Connections {
            target: backend
            function onChanged() {
                if (win.lastMessage !== s.message || win.lastFeedbackId !== s.feedbackId) {
                    win.lastMessage = s.message
                    win.lastFeedbackId = s.feedbackId
                    if (s.message.length) toastTimer.restart()
                    else toastTimer.stop()
                }
            }
        }
    }
    property string lastMessage: ""
    property int lastFeedbackId: 0
    Menu {
        id: songContext; objectName: "songContext"; property int targetIndex: -1; popupType: Popup.Item; width: 180; padding: 6
        background: Rectangle { radius: 12; color: Theme.panel; border.color: Theme.line }
        MenuItem { objectName: "removeSongAction"; text: qsTr("从歌曲库移除"); onTriggered: backend.deleteSongs([songContext.targetIndex]); contentItem: Text { text: parent.text; color: Theme.dark ? "#ff9d9d" : "#bc3445"; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter } background: Rectangle { radius: 7; color: parent.highlighted ? Theme.hover : "transparent" } }
        MenuItem { objectName: "reanalyzeSongAction"; text: qsTr("重新分析"); onTriggered: backend.rebuildSong(songContext.targetIndex); contentItem: Text { text: parent.text; color: Theme.text; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter } background: Rectangle { radius: 7; color: parent.highlighted ? Theme.hover : "transparent" } }
        MenuItem { text: qsTr("批量管理"); onTriggered: { managing=true; selectionAnchor=songContext.targetIndex; selectedSongs=[selectionAnchor] } contentItem: Text { text: parent.text; color: Theme.text; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter } background: Rectangle { radius: 7; color: parent.highlighted ? Theme.hover : "transparent" } }
    }
    Connections {
        target: backend
        function onLibraryChanged() { songContext.close(); clearSongSelection() }
        function onContentChanged() { stemTracks=[]; Qt.callLater(function() { if (s.loaded) focusLoop() }) }
    }
}
