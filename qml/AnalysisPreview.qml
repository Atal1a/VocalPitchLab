import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import VocalPitch 1.0

Popup {
    id: popup
    required property QtObject session
    required property string progressLabel
    required property real progress
    readonly property var info: session ? session.state : null
    readonly property var playback: session ? session.playback : null
    readonly property bool hasCurve: info !== null && info.hasCurve
    readonly property bool hasLead: info !== null && (info.activeSeparation === "mel_bs" || info.activeSeparation === "bs_only")

    anchors.centerIn: parent; modal: true; focus: true; popupType: Popup.Item
    padding: 20; width: Math.min(900, parent.width - 48)
    height: hasCurve ? Math.min(510, parent.height - 48) : 158
    onSessionChanged: if (!session && visible) close()
    background: Rectangle { radius: 21; color: Theme.background; border.color: Theme.line }
    Overlay.modal: Rectangle { color: Theme.dark ? "#88060b13" : "#330f213b" }

    component SourceChoice: Button {
        id: button
        required property string sourceKey
        objectName: "preview-" + sourceKey
        Layout.fillHeight: true; implicitWidth: label.implicitWidth + 24
        highlighted: popup.info !== null && popup.info.source === sourceKey
        onClicked: popup.session.setSource(sourceKey)
        contentItem: Text {
            id: label
            text: button.text; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
            font.pixelSize: 13; font.weight: button.highlighted ? Font.DemiBold : Font.Normal
            color: button.highlighted ? Theme.accent : Theme.text
        }
        background: Rectangle {
            radius: 7
            color: button.highlighted ? Theme.panel : button.hovered || button.visualFocus ? Theme.hover : "transparent"
        }
    }

    contentItem: ColumnLayout {
        spacing: 14
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            Text {
                text: popup.info ? popup.info.title : ""; textFormat: Text.PlainText
                font.pixelSize: 21; font.weight: Font.DemiBold; color: Theme.text
                elide: Text.ElideMiddle; Layout.maximumWidth: 380
            }
            Rectangle {
                color: Theme.selected; radius: 6; implicitWidth: previewType.implicitWidth + 16; implicitHeight: 23
                Text {
                    id: previewType; anchors.centerIn: parent
                    text: popup.hasCurve ? qsTr("曲线预览") : qsTr("音轨预览"); color: Theme.accent; font.pixelSize: 12
                }
            }
            Item { Layout.fillWidth: true }
            Text {
                visible: popup.progress < 100; text: popup.progressLabel; font.pixelSize: 12; color: Theme.muted
                elide: Text.ElideRight; Layout.maximumWidth: 220
            }
            Text {
                visible: popup.progress < 100; text: Math.round(popup.progress) + "%"
                font.pixelSize: 13; color: Theme.accent; font.weight: Font.DemiBold
            }
            AppButton { objectName: "previewClose"; text: qsTr("关闭"); implicitHeight: 32; onClicked: popup.close() }
        }
        Rectangle {
            visible: popup.hasCurve; Layout.fillWidth: true; Layout.fillHeight: true
            color: Theme.panel; radius: 16; border.width: .7; border.color: Theme.line
            Loader {
                anchors.fill: parent; anchors.margins: 16
                active: popup.visible && popup.hasCurve
                sourceComponent: PitchView { objectName: "previewCurve"; controller: popup.session }
            }
        }
        Rectangle {
            color: Theme.panel; radius: 15; border.color: Theme.line; border.width: .7
            Layout.fillWidth: true; implicitHeight: 72
            RowLayout {
                anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 16; spacing: 13
                AppButton {
                    objectName: "previewPlay"; text: popup.info && popup.info.playing ? qsTr("暂停") : qsTr("播放")
                    primary: true; onClicked: popup.session.togglePlay()
                }
                Text { text: popup.playback ? popup.playback.time : ""; color: Theme.text; font.pixelSize: 12 }
                TrackSlider {
                    objectName: "previewSeek"; Layout.fillWidth: true; from: 0
                    to: popup.info ? popup.info.duration : 0; value: popup.playback ? popup.playback.position : 0
                    onMoved: popup.session.seek(value)
                }
                Text { text: popup.info ? popup.info.total : ""; color: Theme.muted; font.pixelSize: 12 }
                Rectangle { implicitWidth: 1; implicitHeight: 18; color: Theme.line }
                Rectangle {
                    implicitWidth: sources.implicitWidth + 6; implicitHeight: 36; radius: 10; color: Theme.control
                    RowLayout {
                        id: sources; anchors.fill: parent; anchors.margins: 3; spacing: 1
                        SourceChoice { sourceKey: "original"; text: qsTr("原声") }
                        SourceChoice { sourceKey: "full"; visible: popup.info !== null && popup.info.hasFullVocals; text: qsTr("人声") }
                        SourceChoice {
                            sourceKey: "vocals"; visible: popup.info !== null && popup.info.activeSeparation !== "original"
                            text: popup.hasLead ? qsTr("主唱") : qsTr("人声")
                        }
                    }
                }
            }
        }
    }
}
