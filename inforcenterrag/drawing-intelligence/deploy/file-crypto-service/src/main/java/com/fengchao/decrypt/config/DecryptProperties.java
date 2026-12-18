package com.fengchao.decrypt.config;

import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties(prefix = "fengchao.decrypt")
public class DecryptProperties {

    /**
     * mock：本机无 SO/中间件时自测；native：调用 libfilelock900.so
     */
    private String mode = "mock";

    /** 中间件密钥地址，例如 http://IP:PORT/sec-server/s/rs/uni */
    private String secServerUrl = "";

    /** 已在中间件后台注册的本机 IP */
    private String clientIp = "";

    /** JNA 加载的 SO 绝对路径 */
    private String libraryPath = "/usr/lib/libfilelock900.so";

    /** 明文输出根目录 */
    private String outputDir = "/var/tmp/fengchao-decrypt/out";

    /** 上传暂存目录 */
    private String uploadDir = "/var/tmp/fengchao-decrypt/upload";

    /** native 模式启动时是否自动拉密钥并 Init */
    private boolean autoInit = true;

    public String getMode() {
        return mode;
    }

    public void setMode(String mode) {
        this.mode = mode;
    }

    public String getSecServerUrl() {
        return secServerUrl;
    }

    public void setSecServerUrl(String secServerUrl) {
        this.secServerUrl = secServerUrl;
    }

    public String getClientIp() {
        return clientIp;
    }

    public void setClientIp(String clientIp) {
        this.clientIp = clientIp;
    }

    public String getLibraryPath() {
        return libraryPath;
    }

    public void setLibraryPath(String libraryPath) {
        this.libraryPath = libraryPath;
    }

    public String getOutputDir() {
        return outputDir;
    }

    public void setOutputDir(String outputDir) {
        this.outputDir = outputDir;
    }

    public String getUploadDir() {
        return uploadDir;
    }

    public void setUploadDir(String uploadDir) {
        this.uploadDir = uploadDir;
    }

    public boolean isAutoInit() {
        return autoInit;
    }

    public void setAutoInit(boolean autoInit) {
        this.autoInit = autoInit;
    }

    public boolean isMock() {
        return "mock".equalsIgnoreCase(mode);
    }
}
