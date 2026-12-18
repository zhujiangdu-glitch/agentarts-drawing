# file-crypto-service（EST/CDG 旁路解密）
#
# 重要：native 模式依赖宿主机机器码/授权（libfilelock900.so + lic）。
# 推荐生产：宿主机直接 java -jar（或 systemd），不要把 SO/lic 打进镜像层。
# Docker 仅作「进程包装」：用 volume 挂载 SO/lic，建议 network_mode=host 或能访问中间件。
#
# 构建：
#   cd drawing-intelligence/deploy/file-crypto-service
#   docker build -t file-crypto-service:0.1.0 .
#
# 运行示例（native，挂载宿主机库与授权）：
#   docker run --rm --network host \
#     -e FILE_CRYPTO_MODE=native \
#     -e FILE_CRYPTO_SEC_URL=http://中间件:8090/sec-server/s/rs/uni \
#     -e FILE_CRYPTO_CLIENT_IP=宿主机已注册IP \
#     -v /usr/lib/libfilelock900.so:/usr/lib/libfilelock900.so:ro \
#     -v /opt/filelocklic.dat:/opt/filelocklic.dat:ro \
#     -v /var/tmp/file-crypto:/var/tmp/file-crypto \
#     -p 18074:18074 \
#     file-crypto-service:0.1.0

FROM eclipse-temurin:11-jre-jammy

WORKDIR /app

ARG JAR_FILE=target/file-crypto-service-0.1.0.jar
COPY ${JAR_FILE} /app/app.jar

ENV FILE_CRYPTO_PORT=18074 \
    FILE_CRYPTO_MODE=mock \
    FILE_CRYPTO_OUT=/var/tmp/file-crypto/out \
    FILE_CRYPTO_UPLOAD=/var/tmp/file-crypto/upload

EXPOSE 18074

# SO 由 volume 挂入；镜像内不捆绑客户二进制
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
