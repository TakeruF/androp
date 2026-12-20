# SPDX-License-Identifier: GPL-3.0-only
cmake_minimum_required(VERSION 3.22)
project(honor_android_dfile LANGUAGES C)
if(NOT ANDROID)
  message(FATAL_ERROR "Use the Android NDK toolchain")
endif()

set(t "${DEPS}/t2")
set(ENABLE_PROGRAMS OFF CACHE BOOL "")
set(ENABLE_TESTING OFF CACHE BOOL "")
set(MBEDTLS_FATAL_WARNINGS OFF CACHE BOOL "")
add_subdirectory("${DEPS}/mbedtls" crypto EXCLUDE_FROM_ALL)

file(GLOB bounds "${DEPS}/bounds/src/*.c")
add_library(bounds STATIC ${bounds})
target_include_directories(bounds PUBLIC "${DEPS}/bounds/include")

# The Linux + mbedTLS source set from nstackx_{util,congestion,core/dfile}/BUILD.gn.
file(GLOB dfile
  "${t}/nstackx_core/dfile/core/*.c"
  "${t}/nstackx_core/platform/unix/dfile/*.c"
  "${t}/nstackx_util/platform/unix/sys_*.c")
# The upstream SetCapabilities function is a no-op. For UDP experiments use
# only a build-local copy with the default link category switched. The original
# source tree, encryption, verification and all other options remain identical.
set(default_source "${t}/nstackx_core/dfile/core/nstackx_dfile.c")
list(REMOVE_ITEM dfile "${default_source}")
file(READ "${default_source}" original)
string(REPLACE "static uint32_t g_wlanCatagory = NSTACKX_WLAN_CAT_TCP;"
  "static uint32_t g_wlanCatagory = NSTACKX_WLAN_CAT_5G;" udp "${original}")
if(udp STREQUAL original)
  message(FATAL_ERROR "Unexpected T2Stack transport configuration")
endif()
set(udp_source "${CMAKE_CURRENT_BINARY_DIR}/nstackx_dfile_udp.c")
file(GENERATE OUTPUT "${udp_source}" CONTENT "${udp}")
add_library(t2_dfile STATIC "${default_source}" ${dfile}
  "${t}/nstackx_congestion/core/nstackx_congestion.c"
  "${t}/nstackx_congestion/platform/unix/sys_congestion.c")
foreach(module dev event getopt log mbedtls socket timer util)
  target_sources(t2_dfile PRIVATE "${t}/nstackx_util/core/nstackx_${module}.c")
endforeach()
target_include_directories(t2_dfile PUBLIC
  "${t}/nstackx_core/dfile/interface"
  "${t}/nstackx_util/interface"
  PRIVATE
  "${t}/nstackx_core"
  "${t}/nstackx_core/dfile/include"
  "${t}/nstackx_congestion/interface"
  "${t}/nstackx_congestion/platform/unix"
  "${t}/nstackx_util/platform/unix")
# Multi-NIF permits looking up the loopback interface by IP instead of
# ignoring short interface names, including "lo".
target_compile_definitions(t2_dfile PRIVATE
  _GNU_SOURCE NSTACKX_WITH_LINUX MBEDTLS_INCLUDED ENABLE_USER_LOG DFINDER_SUPPORT_MULTI_NIF)
target_link_libraries(t2_dfile PRIVATE bounds mbedcrypto)
get_target_property(sources t2_dfile SOURCES)
list(REMOVE_ITEM sources "${default_source}")
# Isolate the missing Wi-Fi speed hint on an offline emulator. For the
# optional large loopback test only, compare a faster initial rate while
# keeping the peer's native completion, timeout and encryption unchanged.
option(AVD_FAST_START "Use an 18 MiB/s initial estimate in the isolated UDP AVD" OFF)
if(AVD_FAST_START)
  set(session "${t}/nstackx_core/dfile/core/nstackx_dfile_session.c")
  file(READ "${session}" initial)
  string(REPLACE "NSTACKX_WLAN_INIT_RATE / MSEC_TICKS_PER_SEC"
    "(18 * 1024 * 1024) / MSEC_TICKS_PER_SEC" fast "${initial}")
  if(fast STREQUAL initial)
    message(FATAL_ERROR "Unexpected T2Stack initial rate")
  endif()
  set(variant "${CMAKE_CURRENT_BINARY_DIR}/nstackx_dfile_session_avd.c")
  file(GENERATE OUTPUT "${variant}" CONTENT "${fast}")
  list(REMOVE_ITEM sources "${session}")
  list(APPEND sources "${variant}")
endif()
add_library(t2_dfile_udp STATIC "${udp_source}" ${sources})
target_include_directories(t2_dfile_udp PUBLIC $<TARGET_PROPERTY:t2_dfile,INCLUDE_DIRECTORIES>)
target_compile_definitions(t2_dfile_udp PRIVATE $<TARGET_PROPERTY:t2_dfile,COMPILE_DEFINITIONS>)
target_link_libraries(t2_dfile_udp PRIVATE bounds mbedcrypto)
foreach(trial dfile-loopback dfile-key-check)
  add_executable(${trial} loopback.c)
  target_compile_options(${trial} PRIVATE -Wall -Wextra -Werror)
  target_link_libraries(${trial} PRIVATE t2_dfile)
endforeach()
target_compile_definitions(dfile-key-check PRIVATE MISMATCH_TEST)
add_executable(dfile-peer peer.c)
target_compile_options(dfile-peer PRIVATE -Wall -Wextra -Werror)
target_link_libraries(dfile-peer PRIVATE t2_dfile)
add_executable(dfile-peer-udp peer.c)
target_compile_options(dfile-peer-udp PRIVATE -Wall -Wextra -Werror)
target_link_libraries(dfile-peer-udp PRIVATE t2_dfile_udp)
# Count the test receiver's loopback data reads without changing the library,
# datagrams, callback path, or peer responses.
target_compile_definitions(dfile-peer-udp PRIVATE TRACE_TEST_UDP)
target_link_options(dfile-peer-udp PRIVATE -Wl,--wrap=recvfrom)
# Keep the unmodified reference peer alongside this lab-only comparison.
add_executable(dfile-peer-progress peer.c legacy_progress.c)
target_compile_options(dfile-peer-progress PRIVATE -Wall -Wextra -Werror)
target_compile_definitions(dfile-peer-progress PRIVATE TRACE_TEST_UDP GUEST_WINDOW)
target_link_libraries(dfile-peer-progress PRIVATE t2_dfile_udp)
target_link_options(dfile-peer-progress PRIVATE -Wl,--wrap=recvfrom -Wl,--wrap=sendto -Wl,--wrap=SendFileDataAck)
add_executable(dfile-loopback-udp loopback.c)
target_compile_options(dfile-loopback-udp PRIVATE -Wall -Wextra -Werror)
target_link_libraries(dfile-loopback-udp PRIVATE t2_dfile_udp)
