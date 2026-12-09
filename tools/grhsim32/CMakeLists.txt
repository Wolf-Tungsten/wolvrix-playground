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
add_custom_target(grhsim32_tools DEPENDS grhsim32_frontend grhsim32_checkpoint_json)

# TODO(M3-M5): build initial_graph, partition, replay, context, assignment_eval,
# score, postcut_refine, pgo_calibrate, codepage and collapse_retry.
# TODO: revisit the standalone execution_plan, source_asc, source_map_fixture,
# activity_trace_fixture, pattern_emit, rtl_rewrite and communication test targets.
