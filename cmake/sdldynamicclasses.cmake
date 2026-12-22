# Embedding fork: only replace sources on SDL3-static. A shared library built
# alongside the archive still compiles the original Objective-C sources.
function(sdl_dynamic_cocoa_classes)
  find_package(Python3 3.7 REQUIRED COMPONENTS Interpreter)
  set(script "${SDL3_SOURCE_DIR}/build-scripts/dynamic_apple_classes.py")
  set(output "${SDL3_BINARY_DIR}/private-cocoa")
  get_target_property(sources SDL3-static SOURCES)
  foreach(source IN LISTS sources)
    if(NOT source MATCHES "[.]m$")
      continue()
    endif()
    get_filename_component(path "${source}" ABSOLUTE)
    get_filename_component(dir "${path}" DIRECTORY)
    get_filename_component(name "${path}" NAME)
    # Recheck the source list if a file gains or loses its first class.
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${path}")
    file(STRINGS "${path}" implementations REGEX "^[ \t]*@implementation ")
    if(NOT implementations OR name STREQUAL "SDL_coreaudio.m") # iOS-only listener
      continue()
    endif()
    set(generated "${output}/${name}")
    set(inputs "${path}" "${script}")
    get_filename_component(stem "${path}" NAME_WE)
    if(EXISTS "${dir}/${stem}.h")
      list(APPEND inputs "${dir}/${stem}.h")
    endif()
    add_custom_command(OUTPUT "${generated}"
      COMMAND "${CMAKE_COMMAND}" -E make_directory "${output}"
      COMMAND Python3::Interpreter "${script}" "${path}" "${generated}"
      DEPENDS ${inputs}
      VERBATIM)
    set_source_files_properties("${generated}" PROPERTIES
      INCLUDE_DIRECTORIES "${dir}" COMPILE_FLAGS "-x objective-c" SKIP_PRECOMPILE_HEADERS ON)
    list(REMOVE_ITEM sources "${source}")
    list(APPEND sources "${generated}")
  endforeach()
  set_property(TARGET SDL3-static PROPERTY SOURCES "${sources}")
endfunction()
