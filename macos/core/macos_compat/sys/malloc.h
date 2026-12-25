/* sys/malloc.h shim for macOS user-space builds.
 *
 * functions.h and construct_eap_frames.h do `#include <sys/malloc.h>` on
 * non-Linux builds. On macOS that header is kernel-only; user-space code
 * must use <stdlib.h> (malloc/free) instead. Because build.sh puts
 * core/macos_compat first on the include path, this file shadows the
 * system header. Only the allocator declarations are needed here.
 *
 * Licensed GPL-3.0-or-later (part of the combined authentication core).
 */
#ifndef JMU_MACOS_SYS_MALLOC_H
#define JMU_MACOS_SYS_MALLOC_H

#include <stdlib.h>
#include <malloc/malloc.h>

#endif
