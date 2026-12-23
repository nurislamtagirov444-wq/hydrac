package io.agentdesk.fx;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.cert.Certificate;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONObject;

/** Transport stubbed in-process. No account login, secrets, sockets, or live inference. */
public final class FxProfilesTest {
  static final String ORIGIN="https://fx-qa.invalid",TOKEN="fx-qa-not-a-real-credential-00000000";
  static final String ROW="{\"provider\":\"chatgpt\",\"profile\":\"owner\",\"display_name\":\"owner\",\"connected\":true,\"status\":\"local_authorization_present\",\"verified_live\":false,\"models\":[{\"id\":\"model-a\",\"efforts\":[\"default\",\"low\"]}]}";
  static String cat(String rows){return "{\"mode\":\"live\",\"profiles\":["+rows+"]}";}
  static void ok(boolean b,String why){if(!b)throw new AssertionError(why);}
  static void invalid(String doc)throws Exception{try{FxClient.parseProfiles(doc);}catch(IOException expected){return;}throw new AssertionError("invalid catalog accepted");}
  static int status=200,opens;static String body;static Conn last;
  static final class Conn extends HttpsURLConnection {
    Conn(URL u){super(u);} public void connect(){} public void disconnect(){} public boolean usingProxy(){return false;}
    public String getCipherSuite(){return "offline";} public Certificate[] getLocalCertificates(){return null;} public Certificate[] getServerCertificates(){return new Certificate[0];}
    public int getResponseCode(){return status;} public String getContentType(){return "application/json; charset=utf-8";} public int getContentLength(){return -1;}
    public String getHeaderField(String name){return "Content-Type".equalsIgnoreCase(name)?getContentType():null;}
    public InputStream getInputStream(){return new ByteArrayInputStream(body.getBytes(StandardCharsets.UTF_8));}
    public OutputStream getOutputStream(){throw new AssertionError("discovery wrote a body");}
  }
  public static void main(String[] args)throws Exception{
    URL.setURLStreamHandlerFactory(p->"https".equals(p)?new URLStreamHandler(){protected URLConnection openConnection(URL u){opens++;last=new Conn(u);return last;}}:null);
    String disconnected=ROW.replace("chatgpt","gemini").replace("local_authorization_present","not_connected").replace("\"connected\":true","\"connected\":false");
    body=cat(ROW.replace("\"models\":","\"secret\":\"SHOULD_NOT_ESCAPE\",\"models\":")+","+disconnected);
    FxClient c=new FxClient(ORIGIN,TOKEN);JSONObject out=c.profiles();
    ok(opens==1 && last.getURL().toString().equals(ORIGIN+"/v1/profiles") && "GET".equals(last.getRequestMethod()),"discovery not a single scoped GET");
    ok(("Bearer "+TOKEN).equals(last.getRequestProperty("Authorization")) && !last.getInstanceFollowRedirects(),"auth / redirect policy");
    ok(out.getJSONArray("profiles").length()==2 && !out.toString().contains("SHOULD_NOT_ESCAPE"),"same alias across providers or field redaction");
    ok(!out.getJSONArray("profiles").getJSONObject(1).getBoolean("verified_live"),"local state not inference");
    ok(FxClient.parseProfiles(cat("")).getJSONArray("profiles").length()==0,"empty catalogue");
    String demo=cat(disconnected.replace("not_connected","demo")).replace("\"mode\":\"live\"","\"mode\":\"demo\"");
    ok(!FxClient.parseProfiles(demo).getJSONArray("profiles").getJSONObject(0).getBoolean("connected"),"demo not connected");
    invalid(cat(ROW+","+ROW));invalid(cat(ROW.replace("local_authorization_present","not_connected")));invalid(cat(ROW.replace("\"verified_live\":false","\"verified_live\":true")));
    invalid(cat(ROW.replace("\"connected\":true","\"connected\":\"true\"")));invalid(cat(ROW.replace("\"low\"","\"default\"")));invalid(cat(ROW.replace("\"efforts\":[\"default\",\"low\"]","\"efforts\":[]")));
    invalid(cat(ROW).replace("\"mode\":\"live\"","\"mode\":\"test\""));
    status=302;try{c.profiles();throw new AssertionError("redirect accepted");}catch(IOException expected){}ok(opens==2,"redirect/retry contacted another origin");
    System.out.println("FX profiles: offline GET/auth/redirect; empty, demo, live, conflicts and redaction passed");
  }
}
