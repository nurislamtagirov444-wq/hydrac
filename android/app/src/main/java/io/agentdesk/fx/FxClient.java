package io.agentdesk.fx;

import java.io.*;
import java.net.URI;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONObject;

public final class FxClient {
  private static final int CAP = 256 * 1024;
  private final String origin, token;
  public FxClient(String origin, String token) throws IOException {
    URI u;
    try { u = new URI(origin == null ? "" : origin.trim()); }
    catch (Exception e) { throw new IOException("Некорректный адрес шлюза"); }
    if (!"https".equalsIgnoreCase(u.getScheme()) || u.getHost() == null || u.getRawUserInfo() != null || u.getRawQuery() != null || u.getRawFragment() != null || !("".equals(u.getRawPath()) || "/".equals(u.getRawPath())) || u.getPort() == 0 || u.getPort() > 65535) throw new IOException("Нужен HTTPS-адрес шлюза без пути, логина и параметров");
    if (token == null || !token.matches("[A-Za-z0-9._~-]{32,256}")) throw new IOException("Некорректный токен локального шлюза");
    this.origin = "https://" + u.getRawAuthority(); this.token = token;
  }
  public String providers() throws IOException { return call("/v1/providers", null); }
  private static void target(String provider, String profile) throws IOException {
    if (!("chatgpt".equals(provider) || "gemini".equals(provider)) || profile == null || !profile.matches("[A-Za-z0-9][A-Za-z0-9_-]{0,47}")) throw new IOException("Укажите провайдера и профиль");
  }
  public String models(String provider, String profile) throws IOException {
    target(provider, profile);
    return call("/v1/models?provider=" + URLEncoder.encode(provider,"UTF-8") + "&profile=" + URLEncoder.encode(profile,"UTF-8"), null);
  }
  public String send(String provider,String profile,String model,String effort,String prompt,boolean allowLive) throws Exception {
    target(provider, profile);
    if (!allowLive) throw new IOException("Нужно разрешение на одну отправку");
    if (model == null || !model.matches("[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}") || effort == null || !effort.matches("default|none|minimal|low|medium|high|xhigh|max")) throw new IOException("Выберите модель и уровень рассуждения");
    if (prompt == null || prompt.trim().isEmpty() || prompt.getBytes(StandardCharsets.UTF_8).length > 8192) throw new IOException("Запрос не должен быть пустым или превышать 8192 байта UTF-8");
    JSONObject j = new JSONObject().put("provider",provider).put("profile",profile).put("model",model).put("effort",effort).put("prompt",prompt).put("allow_live",true).put("max_turns",1);
    return call("/v1/send",j.toString().getBytes(StandardCharsets.UTF_8));
  }
  private String call(String path, byte[] payload) throws IOException {
    if (payload != null && payload.length > 32768) throw new IOException("Тело запроса превышает 32 КиБ");
    HttpsURLConnection c = (HttpsURLConnection) new URL(origin + path).openConnection();
    try {
      c.setInstanceFollowRedirects(false); c.setUseCaches(false); c.setConnectTimeout(10000); c.setReadTimeout(120000);
      c.setRequestProperty("Authorization","Bearer " + token); c.setRequestProperty("Accept","application/json"); c.setRequestProperty("Cache-Control","no-store");
      if (payload != null) {
        c.setRequestMethod("POST"); c.setDoOutput(true); c.setFixedLengthStreamingMode(payload.length);
        c.setRequestProperty("Content-Type","application/json; charset=utf-8"); c.setRequestProperty("Idempotency-Key", UUID.randomUUID().toString());
        try (OutputStream out = c.getOutputStream()) { out.write(payload); }
      }
      int status = c.getResponseCode();
      if (status < 200 || status >= 300) throw new IOException("Шлюз: HTTP " + status);
      String kind = c.getContentType();
      if (kind == null || !"application/json".equalsIgnoreCase(kind.split(";",2)[0].trim())) throw new IOException("Ответ шлюза не JSON");
      if (c.getContentLength() > CAP) throw new IOException("Ответ превышает 256 КиБ");
      try (InputStream in = c.getInputStream(); ByteArrayOutputStream out = new ByteArrayOutputStream()) {
        byte[] buf = new byte[4096]; int n;
        while ((n = in.read(buf)) != -1) { if (n > CAP - out.size()) throw new IOException("Ответ превышает 256 КиБ"); out.write(buf,0,n); }
        return out.toString("UTF-8");
      }
    } finally { c.disconnect(); }
  }
}
