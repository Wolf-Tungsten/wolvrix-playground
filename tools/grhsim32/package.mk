.PHONY: object pch archive

object:
	$(CXX) $(MODEL_CXXFLAGS) -pthread -I"$(MODEL_PACKAGE)" \
		$(if $(MODEL_PCH),-include-pch "$(MODEL_PCH)") -c "$(MODEL_SOURCE)" -o "$(MODEL_OUTPUT)"

pch:
	$(CXX) $(MODEL_CXXFLAGS) -pthread -Wno-pragma-once-outside-header \
		-I"$(MODEL_PACKAGE)" -x c++-header "$(MODEL_SOURCE)" -o "$(MODEL_OUTPUT)"

archive:
	$(AR) rcs "$(MODEL_OUTPUT)" "@$(MODEL_RESPONSE)"
