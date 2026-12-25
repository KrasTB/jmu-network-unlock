/* macos_compat.h — forced into every core compilation unit on macOS
 * via `clang -include core/macos_compat.h` (same technique as the Windows
 * build's `-include core/compat/winposix.h`).
 *
 * Guarantees the BSD integer/byte types (u_char, uint8_t, ...) used by the
 * libpcap callback signatures and the mentohust headers are visible.
 *
 * Licensed GPL-3.0-or-later (part of the combined authentication core).
 */
#ifndef JMU_MACOS_COMPAT_H
#define JMU_MACOS_COMPAT_H

#include <sys/types.h>
#include <stdint.h>
#include <stdlib.h>
#include <unistd.h>

#endif
