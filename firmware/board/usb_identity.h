#pragma once

// Existing controllers recognize this exact USB identifier, including in firmware images.
// Keep the original NVS namespace so installed boards retain their pins and network.
#define USB_BOARD_ID "SpinScreen"
#define USB_GREETING "READY " USB_BOARD_ID " "
#define USB_PONG "PONG " USB_BOARD_ID " "
#define BOARD_NVS "spinscreen"
