# Use the local headers when present, after any caller-supplied paths.
F62_BOOST_INCLUDE := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../ptmp/firrtl-ingest/F62/deps/apt-prefix/usr/include)
ifneq ($(wildcard $(F62_BOOST_INCLUDE)/boost/multiprecision/cpp_int.hpp),)
ifeq ($(filter $(F62_BOOST_INCLUDE),$(subst :, ,$(CPLUS_INCLUDE_PATH))),)
export CPLUS_INCLUDE_PATH := $(if $(CPLUS_INCLUDE_PATH),$(CPLUS_INCLUDE_PATH):)$(F62_BOOST_INCLUDE)
endif
endif
