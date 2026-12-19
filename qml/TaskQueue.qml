import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Rectangle {
    id: card
    required property var s
    signal exportRequested(string key, Item button)
    readonly property var jobs: backend.jobs
    readonly property var waiting: jobs.filter(job => job.state === "queued")
    readonly property var failed: jobs.filter(job => job.state === "failed")
    readonly property var stopped: jobs.filter(job => job.canRetry && job.state !== "failed")
    readonly property var ready: jobs.filter(job => job.state === "stems_ready")
    readonly property color warning: Theme.dark ? "#ff919b" : "#bb3543"
    readonly property real progress: Math.max(0, Math.min(1, s.jobProgress / 100))
    visible: jobs.length > 0
    onVisibleChanged: if (!visible) panel.close()
    implicitHeight: summary.implicitHeight + 20
    color: Theme.panel; radius: 13; border.color: Theme.line

    component TaskButton: Button {
        id: action
        property string tip: ""
        property bool danger: false
        property bool flatStyle: false
        property bool arrow: false
        implicitWidth: Math.max(30, caption.implicitWidth + 18); implicitHeight: 28
        hoverEnabled: true; opacity: enabled ? 1 : .42
        ToolTip.visible: hovered && tip.length > 0
        ToolTip.text: tip; ToolTip.delay: 500
        Accessible.name: tip || text
        background: Rectangle {
            radius: 7
            color: action.down || action.hovered ? Theme.hover : action.flatStyle ? "transparent"
                   : action.arrow ? Theme.panel
                   : action.danger ? (Theme.dark ? "#4b292e" : "#fff0f1") : Theme.selected
            border.color: action.visualFocus ? Theme.accent : action.arrow ? Theme.line : "transparent"
        }
        contentItem: Text {
            id: caption
            text: action.text; font.pixelSize: action.font.pixelSize; font.bold: !action.flatStyle
            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
            color: action.danger ? card.warning : Theme.accent
        }
        font.pixelSize: 12
    }

    component ProgressLine: Rectangle {
        Layout.fillWidth: true; implicitHeight: 4; radius: 2; color: Theme.control
        Rectangle { width: parent.width * card.progress; height: 4; radius: 2; color: Theme.accent }
    }

    component FileLabel: Text {
        Layout.fillWidth: true; color: Theme.text; font.pixelSize: 13; font.bold: true
        textFormat: Text.PlainText; elide: Text.ElideMiddle
        HoverHandler { id: labelHover }
        ToolTip.visible: truncated && labelHover.hovered
        ToolTip.text: text
    }

    ColumnLayout {
        id: summary
        anchors.fill: parent; anchors.margins: 10; spacing: 8
        RowLayout {
            Text { Layout.fillWidth: true; text: qsTr("分析任务"); color: Theme.muted; font.pixelSize: 12 }
            TaskButton {
                objectName: "queueManagerButton"; text: qsTr("任务管理")
                onClicked: panel.visible ? panel.close() : panel.open()
            }
        }
        RowLayout {
            visible: card.s.running; spacing: 6
            FileLabel { objectName: "queueCurrentName"; text: card.s.jobName; font.pixelSize: 12 }
            Text { text: Math.round(card.progress * 100) + "%"; color: Theme.accent; font.pixelSize: 12 }
        }
        ProgressLine { visible: card.s.running }
        RowLayout {
            visible: card.waiting.length + card.failed.length + card.stopped.length + card.ready.length > 0
            Text {
                Layout.fillWidth: true; color: Theme.muted; font.pixelSize: 11
                text: card.waiting.length ? qsTr("%1 首等待中").arg(card.waiting.length)
                      : card.ready.length ? qsTr("%1 项可导出").arg(card.ready.length)
                      : card.stopped.length ? qsTr("%1 项待重试").arg(card.stopped.length) : ""
            }
            Text {
                visible: card.failed.length > 0
                text: qsTr("%1 首失败").arg(card.failed.length); color: card.warning; font.pixelSize: 11
            }
        }
    }

    Popup {
        id: panel; objectName: "queuePanel"
        popupType: Popup.Item; focus: true; padding: 16
        x: card.width + 14; y: card.height - height; width: 466
        height: Math.min(card.Window.height - 142, panelLayout.implicitHeight + 2 * padding)
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
        background: Rectangle { radius: 16; color: Theme.panel; border.color: Theme.line }
        property var selected: []
        readonly property var waitingIds: card.waiting.map(job => job.id)
        readonly property bool allChecked: selected.length === waitingIds.length
        onWaitingIdsChanged: {
            const waiting = new Set(waitingIds)
            selected = selected.filter(key => waiting.has(key))
        }
        onClosed: selected = []
        function move(key, index, step) {
            const y = pending.contentY
            backend.moveQueued(key, step)
            pending.contentY = y
            pending.positionViewAtIndex(index + step, ListView.Contain)
        }
        contentItem: ColumnLayout {
            id: panelLayout; spacing: 12
            RowLayout {
                Text { Layout.fillWidth: true; text: qsTr("任务管理"); font.pixelSize: 18; font.bold: true; color: Theme.text }
                TaskButton { objectName: "closeQueue"; text: "×"; tip: qsTr("关闭"); font.pixelSize: 19; flatStyle: true; onClicked: panel.close() }
            }
            Rectangle {
                visible: card.s.running; Layout.fillWidth: true; implicitHeight: 65
                color: Theme.dark ? "#263445" : "#f0f6fe"; radius: 10
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: 11; spacing: 7
                    RowLayout {
                        spacing: 9
                        Rectangle {
                            implicitWidth: activeLabel.implicitWidth + 18; implicitHeight: 24; radius: 6; color: Theme.selected
                            Text { id: activeLabel; anchors.centerIn: parent; text: qsTr("正在分析"); color: Theme.accent; font.pixelSize: 12; font.bold: true }
                        }
                        FileLabel { text: card.s.jobName }
                        Text {
                            objectName: "jobRowStatus"; Layout.maximumWidth: 154
                            text: card.s.jobMessage; color: Theme.muted; font.pixelSize: 12; elide: Text.ElideRight
                            HoverHandler { id: statusHover }
                            ToolTip.visible: truncated && statusHover.hovered
                            ToolTip.text: text
                        }
                        Text { text: Math.round(card.progress * 100) + "%"; color: Theme.accent; font.pixelSize: 14; font.bold: true }
                    }
                    ProgressLine {}
                }
            }
            RowLayout {
                visible: card.waiting.length > 0
                Text { Layout.fillWidth: true; text: qsTr("等待中") + " · " + card.waiting.length; color: Theme.text; font.pixelSize: 14; font.bold: true }
                TaskButton {
                    objectName: "selectAllQueued"; flatStyle: true
                    text: panel.allChecked ? qsTr("取消全选") : qsTr("全选")
                    onClicked: panel.selected = panel.allChecked ? [] : panel.waitingIds
                }
                TaskButton {
                    objectName: "cancelSelectedJobs"; danger: true; enabled: panel.selected.length > 0
                    text: qsTr("取消排队 (%1)").arg(panel.selected.length)
                    onClicked: backend.cancelQueuedJobs(panel.selected)
                }
            }
            ListView {
                id: pending; objectName: "waitingList"
                visible: count > 0; clip: true; boundsBehavior: Flickable.StopAtBounds
                Layout.fillWidth: true; Layout.preferredHeight: Math.min(count, history.count ? 4 : 8) * 48
                model: panel.visible ? card.waiting : []
                ScrollBar.vertical: ScrollBar {}
                delegate: Rectangle {
                    id: row
                    required property int index
                    required property var modelData
                    readonly property bool chosen: panel.selected.includes(modelData.id)
                    width: pending.width - 6; height: 44; radius: 9
                    color: chosen ? Theme.songSelected : pick.hovered ? Theme.control : "transparent"
                    RowLayout {
                        anchors.fill: parent; anchors.leftMargin: 9; anchors.rightMargin: 6; spacing: 6
                        CheckBox {
                            id: pick; objectName: "selectJob_" + row.modelData.id
                            Layout.fillWidth: true; Layout.fillHeight: true; padding: 0; spacing: 10; hoverEnabled: true
                            Accessible.name: row.modelData.fileName
                            checked: row.chosen
                            onClicked: {
                                const key = row.modelData.id
                                panel.selected = row.chosen ? panel.selected.filter(id => id !== key) : panel.selected.concat(key)
                            }
                            indicator: Rectangle {
                                width: 16; height: 16; y: (pick.height - height) / 2; radius: 4
                                color: row.chosen ? Theme.accent : Theme.panel
                                border.color: row.chosen || pick.visualFocus ? Theme.accent : Theme.muted
                                Text { anchors.centerIn: parent; visible: row.chosen; text: "✓"; color: Theme.dark ? "#10263e" : "white"; font.family: "Segoe UI Symbol"; font.pixelSize: 12 }
                            }
                            contentItem: RowLayout {
                                Text { Layout.leftMargin: 22; Layout.preferredWidth: 28; text: row.index + 1; horizontalAlignment: Text.AlignHCenter; color: Theme.muted; font.pixelSize: 12 }
                                FileLabel { text: row.modelData.fileName }
                                Text { text: row.modelData.mode; color: Theme.muted; font.pixelSize: 12; Layout.rightMargin: 7 }
                            }
                        }
                        TaskButton {
                            objectName: "moveUp_" + row.modelData.id; text: "↑"; tip: qsTr("上移")
                            arrow: true; font.pixelSize: 15; enabled: row.index > 0; onClicked: panel.move(row.modelData.id, row.index, -1)
                        }
                        TaskButton {
                            objectName: "moveDown_" + row.modelData.id; text: "↓"; tip: qsTr("下移")
                            arrow: true; font.pixelSize: 15; enabled: row.index < pending.count - 1; onClicked: panel.move(row.modelData.id, row.index, 1)
                        }
                    }
                }
                spacing: 4
            }
            ListView {
                id: history; objectName: "jobHistory"
                readonly property var groups: [
                    { title: qsTr("失败"), items: card.failed },
                    { title: qsTr("已取消或中断"), items: card.stopped },
                    { title: qsTr("音轨已就绪"), items: card.ready }
                ].filter(group => group.items.length)
                model: panel.visible ? card.failed.concat(card.stopped, card.ready) : []
                visible: count > 0; clip: true; boundsBehavior: Flickable.StopAtBounds
                Layout.fillWidth: true; Layout.fillHeight: true
                Layout.preferredHeight: Math.min(count * 56 + groups.length * 40, 320)
                Layout.minimumHeight: 96
                ScrollBar.vertical: ScrollBar {}
                delegate: Column {
                    id: entry
                    required property var modelData
                    readonly property var group: history.groups.find(g => g.items[0].id === modelData.id)
                    width: history.width - 6
                    Item {
                        visible: !!entry.group; width: parent.width; height: 40
                        Rectangle { width: parent.width; height: 1; color: Theme.line }
                        RowLayout {
                            anchors.fill: parent
                            Text {
                                Layout.fillWidth: true; font.pixelSize: 14; font.bold: true; color: Theme.text
                                text: entry.group ? entry.group.title + " · " + entry.group.items.length : ""
                            }
                            TaskButton {
                                visible: entry.modelData.state === "failed" && card.failed.length > 1
                                objectName: "retryFailedJobs"; text: qsTr("全部重试"); flatStyle: true
                                onClicked: backend.retryJobs(card.failed.map(job => job.id))
                            }
                        }
                    }
                    RowLayout {
                        width: parent.width; height: 56; spacing: 5
                        ItemDelegate {
                            id: detail; Layout.fillWidth: true; Layout.fillHeight: true; padding: 8
                            background: Rectangle { radius: 8; color: detail.hovered && !card.s.running ? Theme.control : "transparent" }
                            onClicked: if (!card.s.running) { backend.viewJob(entry.modelData.id); panel.close() }
                            contentItem: ColumnLayout {
                                spacing: 3
                                FileLabel { text: entry.modelData.fileName }
                                Text {
                                    Layout.fillWidth: true; text: entry.modelData.message; textFormat: Text.PlainText
                                    elide: Text.ElideRight; font.pixelSize: 11; color: Theme.muted
                                    HoverHandler { id: reasonHover }
                                    ToolTip.visible: truncated && reasonHover.hovered; ToolTip.text: text
                                }
                            }
                        }
                        TaskButton {
                            visible: entry.modelData.canRetry; objectName: "retryJob_" + entry.modelData.id
                            text: qsTr("重试"); onClicked: backend.retryJobs([entry.modelData.id])
                        }
                        TaskButton {
                            visible: entry.modelData.state === "stems_ready"; objectName: "analyzeJob_" + entry.modelData.id
                            text: qsTr("完整分析"); onClicked: backend.analyzeReadyJob(entry.modelData.id)
                        }
                        TaskButton {
                            id: exportButton; objectName: "exportJob_" + entry.modelData.id
                            visible: entry.modelData.canExport; enabled: !card.s.exportingStem
                            text: qsTr("导出"); onClicked: card.exportRequested(entry.modelData.id, exportButton)
                        }
                        TaskButton {
                            objectName: "removeJob_" + entry.modelData.id; flatStyle: true; danger: true
                            text: qsTr("删除"); tip: qsTr("删除任务记录"); onClicked: backend.removeJob(entry.modelData.id)
                        }
                    }
                }
            }
        }
    }
}
