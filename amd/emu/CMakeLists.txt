# The simulator's own sources that running one kernel needs: no Linux driver, no interposer, no translator, no plugins on disk.
set(RJ ${CMAKE_SOURCE_DIR}/lib/rocjitsu/src/rocjitsu)
add_library(kxcore STATIC
    ${RJ}/vm/soc.cpp ${RJ}/vm/topology_assembly.cpp ${RJ}/vm/peer_memory_fabric.cpp ${RJ}/vm/amdgpu/partitioning.cpp ${RJ}/stats/execution_statistics.cpp
    ${RJ}/config/config_loader.cpp ${RJ}/config/system_graph.cpp ${RJ}/config/dbt_guest_config.cpp ${RJ}/config/json_fields.cpp
    $<TARGET_OBJECTS:rocjitsu_vm_amdgpu> $<TARGET_OBJECTS:rocjitsu_cu_objects> $<TARGET_OBJECTS:rocjitsu_amdgpu_memory>
    $<TARGET_OBJECTS:rocjitsu_code_object> $<TARGET_OBJECTS:rocjitsu_executable>)
add_executable(kxrun run.cpp)
get_property(schema_dir TARGET rocjitsu_config PROPERTY INCLUDE_DIRECTORIES)
foreach(t kxcore kxrun)
    target_compile_features(${t} PRIVATE cxx_std_20)
    target_include_directories(${t} PRIVATE ${CMAKE_SOURCE_DIR}/lib/rocjitsu/include ${CMAKE_SOURCE_DIR}/lib/rocjitsu/src ${schema_dir})
    target_link_libraries(${t} PRIVATE rocjitsu_cu_execution rocjitsu_kernel_descriptor_scan rocjitsu_analysis_internal rocjitsu_amdgpu_isa_registry
        rocjitsu_ip_discovery rocjitsu_default_topology rocjitsu_statistics rocjitsu_host_cpu simdojo util flatbuffers rj_arith
        rocm_runtime::runtime_headers ZLIB::ZLIB zstd::libzstd Threads::Threads)
    add_dependencies(${t} flatbuffers_schemas)
endforeach()
target_link_libraries(kxrun PRIVATE kxcore)
if(APPLE)
    set_target_properties(ZLIB::ZLIB PROPERTIES INTERFACE_INCLUDE_DIRECTORIES "")      # it is in the SDK, and naming that folder again hides Clang's own headers
    set_source_files_properties(${RJ}/config/dbt_guest_config.cpp PROPERTIES COMPILE_DEFINITIONS MSG_CMSG_CLOEXEC=0)
endif()
