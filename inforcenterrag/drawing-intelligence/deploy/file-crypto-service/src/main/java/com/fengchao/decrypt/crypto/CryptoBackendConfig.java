package com.fengchao.decrypt.crypto;

import com.fengchao.decrypt.config.DecryptProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Primary;
import org.springframework.core.annotation.Order;

import java.nio.file.Files;
import java.nio.file.Path;

@Configuration
public class CryptoBackendConfig {

    private static final Logger log = LoggerFactory.getLogger(CryptoBackendConfig.class);

    @Bean
    @Primary
    public FileCryptoBackend fileCryptoBackend(DecryptProperties props, MockFileCryptoBackend mockBackend) {
        if (props.isMock()) {
            log.warn("fengchao.decrypt.mode=mock —— 仅用于无 SO 环境自测，现场请改为 native");
            return mockBackend;
        }
        return new NativeFileCryptoBackend(props);
    }

    @Bean
    @Order(0)
    public ApplicationRunner decryptBootstrap(DecryptProperties props, FileCryptoBackend backend) {
        return (ApplicationArguments args) -> {
            Files.createDirectories(Path.of(props.getOutputDir()));
            Files.createDirectories(Path.of(props.getUploadDir()));
            if (props.isMock()) {
                backend.initKeys();
                return;
            }
            if (!props.isAutoInit()) {
                log.info("native auto-init disabled；请调用 POST /v1/init");
                return;
            }
            try {
                backend.initKeys();
            } catch (Exception e) {
                log.error("native auto-init failed: {}", e.getMessage());
                log.error("服务仍可启动；可稍后 POST /v1/init，或检查中间件/授权/SO");
            }
        };
    }
}
