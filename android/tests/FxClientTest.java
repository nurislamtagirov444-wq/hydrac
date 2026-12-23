package io.agentdesk.fx;
import java.net.*;import java.io.*;
public final class FxClientTest {
 interface Op {void go() throws Exception;}
 static void deny(Op op)throws Exception{try{op.go();}catch(IOException|IllegalArgumentException accepted){return;}throw new AssertionError("Expected rejection");}
 public static void main(String[] args)throws Exception{
   final String t="local-test-only-not-a-real-secret";
   URL.setURLStreamHandlerFactory(protocol->"https".equals(protocol)?new URLStreamHandler(){protected URLConnection openConnection(URL u){throw new AssertionError("offline test tried HTTP");}}:null);
   for(String u:new String[]{"http://owner.test","https://a@owner.test","https://owner.test/path","https://owner.test/?q=password","https://owner.test#frag"})deny(()->new FxClient(u,t));
   deny(()->new FxClient("https://owner.test","short"));
   final FxClient client=new FxClient("https://owner.test",t);
   deny(()->client.send("chatgpt","owner","sample-model","low","hello",false));
   System.out.println("FX client: invalid endpoints, short token and missing consent rejected offline");
 }
}
