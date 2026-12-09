cmake_minimum_required(VERSION 3.26)
project(grhsim32 LANGUAGES C CXX)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
set(WOLVRIX_ENABLE_MT_KAHYPAR OFF CACHE BOOL "Use the independent six-axis solver" FORCE)
set(WOLVRIX_ENABLE_LIBFST OFF CACHE BOOL "Enable vendored libfst integration" FORCE)
add_subdirectory("${CMAKE_CURRENT_SOURCE_DIR}/../../wolvrix" wolvrix EXCLUDE_FROM_ALL)

add_executable(grhsim32_frontend frontend.cpp)
target_link_libraries(grhsim32_frontend PRIVATE wolvrix::lib)
add_executable(grhsim32_checkpoint_json checkpoint_json.cpp)
target_link_libraries(grhsim32_checkpoint_json PRIVATE wolvrix::lib)
add_executable(grhsim32_schedule EXCLUDE_FROM_ALL schedule.cpp)
target_link_libraries(grhsim32_schedule PRIVATE wolvrix::lib)
add_executable(grhsim32_initial_graph EXCLUDE_FROM_ALL fine_state_probe.cpp)
target_include_directories(grhsim32_initial_graph PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/../../scripts")
target_link_libraries(grhsim32_initial_graph PRIVATE wolvrix::lib)
add_executable(grhsim32_partition EXCLUDE_FROM_ALL partition.cpp)
target_link_libraries(grhsim32_partition PRIVATE wolvrix::lib)
add_custom_target(grhsim32_frontend_tools DEPENDS grhsim32_frontend grhsim32_checkpoint_json)

# TODO: port context and assignment_eval for automatic migration.
# TODO: revisit the standalone execution_plan, source_asc, source_map_fixture,
# activity_trace_fixture, pattern_emit, rtl_rewrite and communication test targets.

set(GRHSIM32_SCRIPTS_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../scripts")
foreach(tool IN ITEMS score postcut_refine pgo_calibrate)
    add_executable(grhsim32_${tool} EXCLUDE_FROM_ALL ${tool}.cpp)
    target_link_libraries(grhsim32_${tool} PRIVATE wolvrix::lib)
endforeach()
target_include_directories(grhsim32_score PRIVATE "${GRHSIM32_SCRIPTS_DIR}")

add_custom_target(grhsim32_analysis_tools DEPENDS
    grhsim32_score grhsim32_postcut_refine grhsim32_pgo_calibrate)
if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    add_library(grhsim32_codepage SHARED EXCLUDE_FROM_ALL codepage.cpp)
    target_link_libraries(grhsim32_codepage PRIVATE ${CMAKE_DL_LIBS})
    add_library(grhsim32_collapse_retry SHARED EXCLUDE_FROM_ALL
        "${GRHSIM32_SCRIPTS_DIR}/xiangshan_codepage_retry.cpp")
    add_dependencies(grhsim32_analysis_tools grhsim32_codepage grhsim32_collapse_retry)
endif()
add_custom_target(grhsim32_tools DEPENDS
    grhsim32_frontend_tools grhsim32_initial_graph grhsim32_partition grhsim32_analysis_tools)

enable_testing()
add_executable(grhsim32_static_communication_test EXCLUDE_FROM_ALL test_communication.cpp)
target_link_libraries(grhsim32_static_communication_test PRIVATE wolvrix::lib)
add_custom_target(grhsim32_analysis_tests DEPENDS grhsim32_analysis_tools grhsim32_static_communication_test)
add_test(NAME grhsim32-static-communication COMMAND grhsim32_static_communication_test)
add_test(NAME grhsim32-score COMMAND "${CMAKE_COMMAND}"
    "-DSCORE=$<TARGET_FILE:grhsim32_score>" "-DWORK=${CMAKE_CURRENT_BINARY_DIR}/tmp/score"
    -P "${CMAKE_CURRENT_SOURCE_DIR}/test_score.cmake")
add_test(NAME grhsim32-postcut-refine COMMAND grhsim32_postcut_refine self-test)
add_test(NAME grhsim32-pgo-calibrate COMMAND grhsim32_pgo_calibrate self-test)
if(TARGET grhsim32_collapse_retry)
    add_test(NAME grhsim32-codepage-preload COMMAND "${CMAKE_COMMAND}" -E env
        "LD_PRELOAD=$<TARGET_FILE:grhsim32_collapse_retry>:$<TARGET_FILE:grhsim32_codepage>"
        REPCUT_CODEPAGE_MODE=auto "$<TARGET_FILE:grhsim32_postcut_refine>" self-test)
endif()
