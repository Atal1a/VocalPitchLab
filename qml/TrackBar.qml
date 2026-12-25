import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import QtQuick.Layouts

ColumnLayout {
    id: root
    property var s
    readonly property var tracks: s ? (s.tracks || []) : []
    readonly property bool needsNotesHint: tracks.some(row => row.available !== false && row.needsNotes === true
                                                               && row.notesBusy !== true && !(row.notesError || "").length)
    spacing: 4

    FileDialog {
        id: trackExportDialog; objectName: "trackExportDialog"
        title: qsTr("保存音轨"); fileMode: FileDialog.SaveFile
        nameFilters: [qsTr("WAV 音频 (*.wav)")]; defaultSuffix: "wav"
        onAccepted: backend.exportStem(selectedFile)
        onRejected: backend.discardStemExport()
    }

    function exportTrack(trackId) {
        if (trackExportDialog.visible) return
        const file = backend.prepareTrackExport(trackId)
        if (file.toString().length) {
            trackExportDialog.selectedFile = file
            trackExportDialog.open()
        }
    }

    Text {
        objectName: "trackNotesHint"; visible: root.needsNotesHint
        Layout.fillWidth: true; Layout.leftMargin: 4
        text: qsTr("点击各轨「提取音符」手动提取并显示主音（音符块）")
        color: Theme.muted; font.pixelSize: 11; elide: Text.ElideRight
    }

    Repeater {
        model: root.tracks
        delegate: Rectangle {
            id: row
            required property var modelData
            readonly property bool isActive: modelData.active === true
            readonly property bool isShown: modelData.visible === true
            readonly property bool isAvailable: modelData.available !== false
            readonly property bool hasError: (modelData.notesError || "").length > 0
            Layout.fillWidth: true; implicitHeight: 36; radius: 9
            color: isActive ? Theme.selected : (rowHover.hovered ? Theme.hover : "transparent")
            border.color: isActive ? modelData.color : "transparent"
            border.width: isActive ? 1 : 0
            opacity: isAvailable ? 1 : .52
            Behavior on color { ColorAnimation { duration: 120 } }
            HoverHandler { id: rowHover; cursorShape: isAvailable ? Qt.PointingHandCursor : Qt.ArrowCursor }
            Rectangle {
                visible: row.isActive; anchors.left: parent.left; anchors.leftMargin: 1
                anchors.verticalCenter: parent.verticalCenter; width: 3; height: 18; radius: 1.5
                color: modelData.color
            }
            MouseArea {
                anchors.fill: parent; enabled: row.isAvailable
                onClicked: backend.setActiveTrack(modelData.id)
            }
            RowLayout {
                anchors.fill: parent; anchors.leftMargin: 10; anchors.rightMargin: 8; spacing: 8
                AppButton {
                    objectName: "trackVisible-" + modelData.id
                    text: row.isShown ? qsTr("显示") : qsTr("隐藏"); primary: row.isShown
                    implicitHeight: 26; enabled: row.isAvailable
                    tip: row.isShown ? qsTr("隐藏该音轨曲线") : qsTr("在画布叠加该音轨曲线")
                    onClicked: backend.toggleTrackVisible(modelData.id)
                }
                Rectangle { width: 10; height: 10; radius: 5; color: modelData.color; opacity: row.isShown ? 1 : .45 }
                Text {
                    text: modelData.label; color: Theme.text; font.pixelSize: 13
                    font.weight: row.isActive ? Font.DemiBold : Font.Normal
                    Layout.preferredWidth: 56; elide: Text.ElideRight
                }
                Rectangle {
                    visible: row.isActive; implicitWidth: 32; implicitHeight: 18; radius: 5; color: Theme.accent
                    Text {
                        anchors.centerIn: parent; text: qsTr("当前"); font.pixelSize: 10; font.bold: true
                        color: Theme.dark ? "#10263e" : "white"
                    }
                }
                Text {
                    Layout.preferredWidth: 92; Layout.maximumWidth: 120
                    text: modelData.status || ""; elide: Text.ElideRight; font.pixelSize: 11
                    color: row.hasError ? (Theme.dark ? "#ff9d9d" : "#bc3445") : Theme.muted
                    verticalAlignment: Text.AlignVCenter
                }
                Item { Layout.fillWidth: true }
                AppButton {
                    objectName: "extractNotes-" + modelData.id
                    visible: row.isAvailable && modelData.needsNotes === true && modelData.notesBusy !== true
                    text: qsTr("提取音符"); implicitHeight: 26
                    onClicked: backend.extractTrackNotes(modelData.id)
                }
                AppButton {
                    objectName: "retryNotes-" + modelData.id
                    visible: row.isAvailable && row.hasError && modelData.notesBusy !== true
                    text: qsTr("重试提取"); implicitHeight: 26
                    onClicked: backend.retryTrackNotes(modelData.id)
                }
                Text {
                    visible: modelData.notesBusy === true
                    text: qsTr("正在提取音符…"); color: Theme.accent; font.pixelSize: 11
                }
                AppButton {
                    objectName: "trackMute-" + modelData.id
                    text: modelData.muted ? qsTr("已静音") : qsTr("静音")
                    primary: modelData.muted === true; implicitHeight: 26; enabled: row.isAvailable
                    onClicked: backend.toggleTrackMute(modelData.id)
                }
                AppButton {
                    objectName: "exportTrack-" + modelData.id
                    text: modelData.exporting ? qsTr("正在导出…") : qsTr("导出音轨")
                    implicitHeight: 26; enabled: row.isAvailable && modelData.exporting !== true
                    onClicked: root.exportTrack(modelData.id)
                }
                Rectangle { implicitWidth: 1; implicitHeight: 18; color: Theme.line }
                Text { text: qsTr("音量"); color: Theme.muted; font.pixelSize: 11 }
                TrackSlider {
                    id: trackVolumeSlider
                    objectName: "trackVolume-" + modelData.id
                    Layout.preferredWidth: 96; implicitHeight: 26; from: 0; to: 1
                    value: modelData.volume; enabled: row.isAvailable
                    onMoved: backend.setTrackVolume(modelData.id, value)
                    onPressedChanged: if (!pressed) backend.commitTrackVolume(modelData.id, value)
                }
                Text {
                    text: Math.round(trackVolumeSlider.value * 100) + "%"
                    color: Theme.muted; font.pixelSize: 11; Layout.preferredWidth: 30; horizontalAlignment: Text.AlignRight
                }
            }
            Rectangle {
                anchors.bottom: parent.bottom; anchors.left: parent.left; anchors.right: parent.right
                height: 1; color: Theme.line; opacity: .45
            }
        }
    }
}
