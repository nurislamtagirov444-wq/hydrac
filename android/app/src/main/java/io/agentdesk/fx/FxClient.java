package io.agentdesk.fx;

import java.io.*;
import java.net.URI;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import javax.net.ssl.HttpsURLConnection;
import org.json.*;
import java.util.HashSet;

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
  public JSONObject profiles() throws IOException {
    return parseProfiles(call("/v1/profiles", null));
  }

  private static IOException invalidCatalog() {
    return new IOException("Некорректный список профилей шлюза");
  }
  private static String field(JSONObject row, String name) throws IOException {
    Object v=row.opt(name);
    if (!(v instanceof String)) throw invalidCatalog();
    return (String)v;
  }
  private static JSONArray list(JSONObject row,String name,int min,int max) throws IOException {
    JSONArray a=row.optJSONArray(name);
    if(a==null || a.length()<min || a.length()>max) throw invalidCatalog();
    return a;
  }

  // Check size and nesting before allocating a recursive JSON object graph.
  private static void guardCatalog(String s) throws IOException {
    if(s==null || s.length()>CAP || s.getBytes(StandardCharsets.UTF_8).length>CAP) throw invalidCatalog();
    int depth=0; boolean quoted=false, escaped=false;
    for(int i=0;i<s.length();i++) {
      char c=s.charAt(i);
      if(quoted){
        if(c<32) throw invalidCatalog();
        if(escaped) escaped=false;
        else if(c=='\\') escaped=true;
        else if(c=='"') quoted=false;
      } else if(c=='"') quoted=true;
      else if(c=='['||c=='{'){ if(++depth>12) throw invalidCatalog(); }
      else if(c==']'||c=='}'){ if(--depth<0) throw invalidCatalog(); }
      else if(c=='\''||c=='/'||c=='#'||(c<32&&c!='\n'&&c!='\r'&&c!='\t')) throw invalidCatalog();
    }
    if(quoted||depth!=0) throw invalidCatalog();
  }

  static JSONObject parseProfiles(String json) throws IOException {
    guardCatalog(json);
    try {
      JSONTokener t=new JSONTokener(json); Object v=t.nextValue();
      if(!(v instanceof JSONObject) || t.nextClean()!=0) throw invalidCatalog();
      JSONObject src=(JSONObject)v; String mode=field(src,"mode");
      if(!mode.matches("demo|live")) throw invalidCatalog();
      JSONArray rows=list(src,"profiles",0,256), cleanRows=new JSONArray();
      HashSet<String> seen=new HashSet<>();
      for(int i=0;i<rows.length();i++){
        JSONObject row=rows.optJSONObject(i);
        if(row==null) throw invalidCatalog();
        String p=field(row,"provider"), a=field(row,"profile"), label=field(row,"display_name"), status=field(row,"status");
        target(p,a);
        if(!seen.add(p+":"+a) || label.trim().isEmpty() || label.length()>128) throw invalidCatalog();
        for(int q=0;q<label.length();q++){
          char c=label.charAt(q);
          if(Character.isISOControl(c)||Character.getType(c)==Character.FORMAT||c==0x2028||c==0x2029) throw invalidCatalog();
        }
        Object connected=row.opt("connected");
        if(!(connected instanceof Boolean) || !Boolean.FALSE.equals(row.opt("verified_live")) ||
           !status.matches("demo|local_authorization_present|not_connected|local_state_unusable") ||
           ("demo".equals(mode)!="demo".equals(status)) ||
           (((Boolean)connected).booleanValue()!="local_authorization_present".equals(status))) throw invalidCatalog();
        JSONArray models=list(row,"models",1,256), cm=new JSONArray();
        HashSet<String> mi=new HashSet<>();
        for(int j=0;j<models.length();j++){
          JSONObject m=models.optJSONObject(j);
          if(m==null) throw invalidCatalog();
          String id=field(m,"id");
          if(!id.matches("[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")||!mi.add(id)) throw invalidCatalog();
          JSONArray efforts=list(m,"efforts",1,8), ce=new JSONArray();
          HashSet<String> ei=new HashSet<>();
          for(int k=0;k<efforts.length();k++){
            Object e=efforts.opt(k);
            if(!(e instanceof String)||!((String)e).matches("default|none|minimal|low|medium|high|xhigh|max")||!ei.add((String)e)) throw invalidCatalog();
            ce.put(e);
          }
          cm.put(new JSONObject().put("id",id).put("efforts",ce));
        }
        cleanRows.put(new JSONObject().put("provider",p).put("profile",a).put("display_name",label)
          .put("connected",connected).put("status",status).put("verified_live",false).put("models",cm));
      }
      return new JSONObject().put("mode",mode).put("profiles",cleanRows);
    } catch(JSONException e){ throw invalidCatalog(); }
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
