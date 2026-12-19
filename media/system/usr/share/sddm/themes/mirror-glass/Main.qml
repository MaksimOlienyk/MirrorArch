import QtQuick 2.15
import SddmComponents 2.0

Rectangle {
    id: root
    width: 1920
    height: 1080
    color: "#27394e"

    // Background
    Image {
        anchors.fill: parent
        source: Qt.resolvedUrl("background/blurred.jpg")
        fillMode: Image.PreserveAspectCrop
        smooth: true
    }
    Rectangle {
        anchors.fill: parent
        color: "#420b1628"
    }

    // Session
    Item {
        id: session
        property int index: sessionModel.lastIndex
    }

    // Clock
    Text {
        id: clock
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: panel.top
        anchors.bottomMargin: 28 - (1-panel.scale)*panel.height/2
        text: Qt.formatDateTime(new Date(), "HH:mm")
        color: "white"
        font.family: "JetBrains Mono"
        font.pixelSize: Math.min(92,root.height*0.095)
    }

    // Date
    Text {
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: clock.top
        anchors.bottomMargin: 8
        text: Qt.formatDateTime(new Date(), "dddd, dd MMMM yyyy")
        color: "#e6ffffff"
        font.family: "JetBrains Mono"
        font.pixelSize: 17
    }

    Timer {
        interval: 1000
        running: true
        repeat: true
        onTriggered: clock.text = Qt.formatDateTime(new Date(), "HH:mm")
    }

    // Login panel
    Rectangle {
        id: panel
        scale: Math.min(1,root.height / 850)
        width: 390
        height: 465
        anchors.centerIn: parent
        radius: 32
        color: "#35dce4ef"
        border.color: "#65ffffff"
        border.width: 1

        Column {
            anchors.fill: parent
            anchors.margins: 30
            spacing: 17

            // Avatar
Item {
    width: parent.width
    height: 210

    Rectangle {
        width: 200
        height: 200
        radius: 100
        anchors.centerIn: parent
        color: "#334d67"
        Text {
            anchors.centerIn: parent
            text: String(config.LoginName).slice(0,1).toUpperCase()
            color: "#e9f5ff"
            font.family: "JetBrains Mono"
            font.pixelSize: 82
        }
    }

    Rectangle {
        width: 200
        height: 200
        radius: 100
        anchors.centerIn: parent
        color: "transparent"
        border.color: "#90ffffff"
        border.width: 2
    }
}

            // Username
            Text {
                width: parent.width
                text: config.LoginName
                color: "white"
                font.family: "JetBrains Mono"
                font.pixelSize: 19
                horizontalAlignment: Text.AlignHCenter
            }

            // Password field
            Rectangle {
                width: parent.width
                height: 52
                radius: 16
                color: "#25ffffff"
                border.color: password.activeFocus ? "#c0ffffff" : "#55ffffff"
                border.width: 1

                TextInput {
                    id: password
                    anchors.fill: parent
                    anchors.leftMargin: 18
                    anchors.rightMargin: 18
                    verticalAlignment: TextInput.AlignVCenter
                    color: "white"
                    font.family: "JetBrains Mono"
                    font.pixelSize: 15
                    echoMode: TextInput.Password
                    passwordCharacter: "●"
                    focus: true
                    clip: true

                    Keys.onReturnPressed: {
                        sddm.login(config.LoginName, password.text, session.index)
                    }
                }

                Text {
                    anchors.left: parent.left
                    anchors.leftMargin: 18
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Password"
                    color: "#aaffffff"
                    font.family: "JetBrains Mono"
                    font.pixelSize: 14
                    visible: password.text.length === 0
                }
            }

            // Unlock button
            Rectangle {
                width: parent.width
                height: 50
                radius: 16
                color: unlockArea.containsMouse ? "#dce8f5" : "#b8dce8f5"

                Text {
                    anchors.centerIn: parent
                    text: "UNLOCK"
                    color: "#202735"
                    font.family: "JetBrains Mono"
                    font.pixelSize: 14
                    font.bold: true
                }

                MouseArea {
                    id: unlockArea
                    anchors.fill: parent
                    hoverEnabled: true

                    onClicked: {
                        sddm.login(config.LoginName, password.text, session.index)
                    }
                }
            }

            Item {
                width: parent.width
                height: 10
            }
        }
    }

    // Power and reboot buttons
    Row {
        anchors.bottom: parent.bottom
        anchors.right: parent.right
        anchors.margins: 30
        spacing: 12

        Repeater {
            model: [
                { symbol: "⏻", action: "power" },
                { symbol: "↻", action: "reboot" }
            ]

            delegate: Rectangle {
                width: 48
                height: 48
                radius: 24
                color: buttonArea.containsMouse ? "#65ffffff" : "#30ffffff"
                border.color: "#65ffffff"
                border.width: 1

                Text {
                    anchors.centerIn: parent
                    text: modelData.symbol
                    color: "white"
                    font.pixelSize: 22
                }

                MouseArea {
                    id: buttonArea
                    anchors.fill: parent
                    hoverEnabled: true

                    onClicked: {
                        if (modelData.action === "power")
                            sddm.powerOff()
                        else
                            sddm.reboot()
                    }
                }
            }
        }
    }

    // Login failure handler
    Connections {
        target: sddm

        function onLoginFailed() {
            password.text = ""
        }
    }

    Component.onCompleted: password.forceActiveFocus()
}
