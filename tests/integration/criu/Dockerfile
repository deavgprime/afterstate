FROM python@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7
RUN apt-get update && apt-get install -y --no-install-recommends build-essential pkg-config libprotobuf-dev libprotobuf-c-dev protobuf-c-compiler protobuf-compiler libnl-3-dev libcap-dev libnet1-dev libaio-dev libgnutls28-dev python3-protobuf && rm -rf /var/lib/apt/lists/*
ADD --checksum=sha256:ce8aedb004a671b5edf9c9f1ee5f867b6c0cb2a8d57180cff3833d9161bce54c https://codeload.github.com/checkpoint-restore/criu/tar.gz/3ce556b7e8291c1bfdca974962f6282d7802b69f /tmp/criu.tar.gz
RUN echo 'ce8aedb004a671b5edf9c9f1ee5f867b6c0cb2a8d57180cff3833d9161bce54c  /tmp/criu.tar.gz' | sha256sum -c - && mkdir /opt/criu && tar -xzf /tmp/criu.tar.gz -C /opt/criu --strip-components=1 && make -C /opt/criu -j2 criu && cp /opt/criu/criu/criu /usr/local/sbin/criu
CMD ["sleep", "infinity"]
