import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Popup {
    id: manager
    readonly property var info: backend.cacheInfo
    readonly property var categories: [qsTr("解码音频"), qsTr("分离音轨"), qsTr("分析结果")]
    readonly property var colors: Theme.dark ? ["#6badff", "#42cbb6", "#bd9ef0"] : ["#147bea", "#1ca998", "#9f79db"]
    readonly property color warning: Theme.dark ? "#ff979e" : "#b62d3c"
    readonly property bool mayClean: info.canClean && !info.busy
    property bool confirming: false

    anchors.centerIn: parent; modal: true; focus: true; popupType: Popup.Item
    width: 520; height: body.implicitHeight + 2 * padding; padding: 24
    closePolicy: info.cleaning || confirming ? Popup.NoAutoClose : Popup.CloseOnEscape | Popup.CloseOnPressOutside
    onAboutToShow: {
        confirming = false
        backend.scanCache()
    }
    onMayCleanChanged: if (!mayClean) confirming = false
    background: Rectangle { radius: 19; color: Theme.panel; border.color: Theme.line }
    Overlay.modal: Rectangle { color: Theme.dark ? "#88060b13" : "#451a273e" }

    function sizeLabel(bytes) {
        if (bytes < 1024) return bytes + " B"
        if (bytes < 1024 ** 2) return (bytes / 1024).toFixed(2) + " KB"
        if (bytes < 1024 ** 3) return (bytes / 1024 ** 2).toFixed(2) + " MB"
        return (bytes / 1024 ** 3).toFixed(2) + " GB"
    }

    component TextAction: Button {
        id: action
        implicitWidth: label.implicitWidth + 12; implicitHeight: 32; padding: 6; hoverEnabled: true
        opacity: enabled ? 1 : .45
        background: Rectangle { color: action.hovered || action.visualFocus ? Theme.selected : "transparent"; radius: 8 }
        contentItem: Text {
            id: label; text: action.text; color: Theme.accent; font.pixelSize: 13; font.weight: Font.DemiBold
            verticalAlignment: Text.AlignVCenter; horizontalAlignment: Text.AlignHCenter
        }
    }

    contentItem: ColumnLayout {
        id: body; spacing: 16
        Keys.onEscapePressed: event => {
            event.accepted = manager.confirming
            manager.confirming = false
        }
        RowLayout {
            Text {
                Layout.fillWidth: true; color: Theme.text; font.pixelSize: 21; font.bold: true
                text: manager.confirming ? qsTr("确认清理缓存？") : qsTr("缓存空间")
            }
            TextAction {
                objectName: "closeCacheManager"; visible: !manager.confirming
                enabled: !manager.info.cleaning; text: qsTr("完成"); onClicked: manager.close()
            }
        }
        ColumnLayout {
            visible: !manager.confirming; spacing: 14
            RowLayout {
                spacing: 12
                Text {
                    objectName: "cacheTotal"; text: manager.sizeLabel(manager.info.total)
                    color: Theme.text; font.pixelSize: 28; font.bold: true
                }
                Text { Layout.fillWidth: true; text: qsTr("缓存占用"); font.pixelSize: 13; color: Theme.muted }
                TextAction {
                    objectName: "rescanCache"; enabled: !manager.info.busy; text: qsTr("重新扫描")
                    onClicked: backend.scanCache()
                }
            }
            Rectangle {
                Layout.fillWidth: true; implicitHeight: 14; radius: 5
                color: manager.info.total ? "transparent" : Theme.control
                Row {
                    id: segments; anchors.fill: parent; spacing: 3
                    readonly property int gaps: manager.info.groups.filter(group => group.used > 0).length - 1
                    Repeater {
                        model: manager.info.groups
                        Rectangle {
                            required property var modelData
                            required property int index
                            visible: modelData.used > 0; height: segments.height; radius: 4
                            width: manager.info.total ? (segments.width - segments.spacing * segments.gaps) * modelData.used / manager.info.total : 0
                            color: manager.colors[index]
                        }
                    }
                }
            }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 0
                RowLayout {
                    Layout.fillWidth: true; Layout.preferredHeight: 34
                    Text { Layout.fillWidth: true; text: qsTr("类别"); font.pixelSize: 12; color: Theme.muted }
                    Text { Layout.preferredWidth: 135; horizontalAlignment: Text.AlignRight; text: qsTr("占用空间"); font.pixelSize: 12; color: Theme.muted }
                    Text { Layout.preferredWidth: 135; horizontalAlignment: Text.AlignRight; text: qsTr("可清理"); font.pixelSize: 12; color: Theme.muted }
                }
                Repeater {
                    model: manager.info.groups
                    Item {
                        id: row
                        required property int index
                        required property var modelData
                        Layout.fillWidth: true; implicitHeight: 42
                        Rectangle { width: parent.width; height: 1; color: Theme.line }
                        RowLayout {
                            anchors.fill: parent
                            Rectangle { implicitWidth: 9; implicitHeight: 9; radius: 5; color: manager.colors[row.index] }
                            Text { Layout.leftMargin: 5; Layout.fillWidth: true; text: manager.categories[row.index]; font.pixelSize: 14; color: Theme.text }
                            Text {
                                Layout.preferredWidth: 135; horizontalAlignment: Text.AlignRight; font.pixelSize: 14; color: Theme.text
                                text: manager.sizeLabel(row.modelData.used)
                            }
                            Text {
                                Layout.preferredWidth: 135; horizontalAlignment: Text.AlignRight; font.pixelSize: 14; color: Theme.text
                                text: manager.sizeLabel(row.modelData.available)
                            }
                        }
                    }
                }
            }
        }
        Rectangle {
            Layout.fillWidth: true; implicitHeight: 76; radius: 12
            color: Theme.dark ? Theme.selected : "#eff6ff"
            RowLayout {
                anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 16
                ColumnLayout {
                    spacing: 3
                    Text { text: qsTr("预计可释放"); color: Theme.muted; font.pixelSize: 12 }
                    Text {
                        objectName: "cacheAvailable"; text: manager.sizeLabel(manager.info.available)
                        color: Theme.accent; font.pixelSize: 22; font.bold: true
                    }
                }
                Item { Layout.fillWidth: true }
                AppButton {
                    objectName: "reviewCacheCleanup"; text: qsTr("清理缓存…"); primary: true
                    visible: !manager.confirming; enabled: manager.mayClean; Layout.minimumWidth: 114
                    onClicked: { manager.confirming = true; cancelCleanup.forceActiveFocus() }
                }
                ColumnLayout {
                    visible: manager.confirming; spacing: 3
                    Text { text: qsTr("待清理文件数"); color: Theme.muted; font.pixelSize: 12 }
                    Text {
                        objectName: "cacheFileCount"; text: manager.info.count
                        color: Theme.text; font.pixelSize: 22; font.bold: true
                    }
                }
            }
        }
        Text {
            objectName: "cacheStatus"; Layout.fillWidth: true; visible: !manager.confirming && text.length > 0
            text: manager.info.removed ? qsTr("已释放 %1。").arg(manager.sizeLabel(manager.info.removed)) + (manager.info.message ? " " + manager.info.message : "") : manager.info.message
            textFormat: Text.PlainText; wrapMode: Text.Wrap
            color: manager.info.error ? manager.warning : Theme.text; font.pixelSize: 13
        }
        Text {
            Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 12; color: Theme.muted
            text: qsTr("仅清理确认不再使用的缓存。原文件、曲库和历史分析结果会保留。")
        }
        RowLayout {
            visible: manager.confirming; spacing: 10
            Text { Layout.fillWidth: true; text: qsTr("清理后无法撤销。"); color: manager.warning; font.pixelSize: 13 }
            AppButton {
                id: cancelCleanup; objectName: "cancelCacheCleanup"; text: qsTr("取消")
                onClicked: manager.confirming = false
            }
            AppButton {
                objectName: "confirmCacheCleanup"; text: qsTr("确认清理"); primary: true
                enabled: manager.confirming && manager.mayClean
                onClicked: { manager.confirming = false; backend.cleanCache() }
            }
        }
    }
}
