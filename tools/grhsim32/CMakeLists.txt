cmake_minimum_required(VERSION 3.26)
project(grhsim32 LANGUAGES C CXX)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
set(WOLVRIX_ENABLE_MT_KAHYPAR OFF CACHE BOOL "Replay labels from the independent six-axis solver" FORCE)
# The portable GrhSIM tools do not emit waveform/FST artifacts. Keep the
# optional libfst integration out of this build so native tools do not require
# a host ZLIB development library (which may be absent on compute nodes).
set(WOLVRIX_ENABLE_LIBFST OFF CACHE BOOL "Enable vendored libfst integration" FORCE)
add_subdirectory("${CMAKE_CURRENT_SOURCE_DIR}/../../wolvrix" wolvrix EXCLUDE_FROM_ALL)
set(REPO "${CMAKE_CURRENT_SOURCE_DIR}/../..")
foreach(pair IN ITEMS "frontend;frontend.cpp" "initial_graph;fine_state_probe.cpp"
        "partition;../../scripts/repcut_grhsim_partition.cpp"
        "replay;../../scripts/repcut_grhsim_replay.cpp"
        "context;../../scripts/repcut_grhsim_context_probe.cpp"
        "assignment_eval;../../scripts/repcut_grhsim_assignment_eval.cpp"
        "execution_plan;../../scripts/repcut_grhsim_execution_plan.cpp"
        "source_asc;source_asc.cpp"
        "source_map_fixture;source_map_fixture.cpp"
        "activity_trace_fixture;activity_trace_fixture.cpp"
        "pattern_emit;pattern_emit.cpp"
        "rtl_rewrite;rtl_rewrite.cpp")
    list(GET pair 0 name)
    list(GET pair 1 source)
    if(name MATCHES "^(execution_plan|source_asc|source_map_fixture|activity_trace_fixture|rtl_rewrite|pattern_emit)$")
        add_executable(grhsim32_${name} EXCLUDE_FROM_ALL "${source}")
    else()
        add_executable(grhsim32_${name} "${source}")
    endif()
    target_link_libraries(grhsim32_${name} PRIVATE wolvrix::lib)
    target_include_directories(grhsim32_${name} PRIVATE "${REPO}/scripts" "${CMAKE_CURRENT_SOURCE_DIR}")
    target_compile_options(grhsim32_${name} PRIVATE -Wno-subobject-linkage)
endforeach()
add_executable(grhsim32_score score.cpp)
target_include_directories(grhsim32_score PRIVATE "${REPO}/scripts")
target_link_libraries(grhsim32_score PRIVATE wolvrix::lib)
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    set(GRHSIM32_TOOLS_ARCH_FLAGS "-march=native -ffp-contract=off" CACHE STRING "Target architecture flags for grhsim32 optimizer tools (clear for generic)")
else()
    set(GRHSIM32_TOOLS_ARCH_FLAGS "" CACHE STRING "Target architecture flags for grhsim32 optimizer tools")
endif()
separate_arguments(_grhsim32_arch_flags UNIX_COMMAND "${GRHSIM32_TOOLS_ARCH_FLAGS}")

find_package(Threads REQUIRED)
add_executable(grhsim32_postcut_refine postcut_refine.cpp)
target_include_directories(grhsim32_postcut_refine PRIVATE "${REPO}/scripts")
target_link_libraries(grhsim32_postcut_refine PRIVATE wolvrix::lib Threads::Threads)
add_executable(grhsim32_pgo_calibrate pgo_calibrate.cpp)
target_include_directories(grhsim32_pgo_calibrate PRIVATE "${REPO}/scripts" "${CMAKE_CURRENT_SOURCE_DIR}")
target_link_libraries(grhsim32_pgo_calibrate PRIVATE wolvrix::lib)
if(_grhsim32_arch_flags)
    target_compile_options(grhsim32_postcut_refine PRIVATE ${_grhsim32_arch_flags})
    target_compile_options(grhsim32_pgo_calibrate PRIVATE ${_grhsim32_arch_flags})
endif()
add_library(grhsim32_codepage SHARED codepage.cpp)
target_link_libraries(grhsim32_codepage PRIVATE ${CMAKE_DL_LIBS})
add_library(grhsim32_collapse_retry SHARED "${REPO}/scripts/xiangshan_codepage_retry.cpp")
add_custom_target(grhsim32_tools DEPENDS grhsim32_frontend grhsim32_initial_graph
    grhsim32_partition grhsim32_replay grhsim32_context grhsim32_assignment_eval grhsim32_score
    grhsim32_postcut_refine grhsim32_pgo_calibrate grhsim32_codepage grhsim32_collapse_retry)

enable_testing()
add_executable(grhsim32_static_communication_test EXCLUDE_FROM_ALL test_communication.cpp)
target_link_libraries(grhsim32_static_communication_test PRIVATE wolvrix::lib)
add_test(NAME grhsim32-static-communication COMMAND grhsim32_static_communication_test)
add_test(NAME grhsim32-postcut-refine COMMAND grhsim32_postcut_refine self-test)
add_test(NAME grhsim32-pgo-calibrate COMMAND grhsim32_pgo_calibrate self-test)
