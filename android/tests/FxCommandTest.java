package io.agentdesk.fx;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
public final class FxCommandTest {
  static void check(boolean b,String m){if(!b)throw new AssertionError(m);}
  static String cmd(String p,String a,String m,String e,String q){return FxCommand.compose(p,a,m,e,q);}
  static void invalid(String p,String a,String m,String e,String q){try{cmd(p,a,m,e,q);}catch(IllegalArgumentException ok){return;}throw new AssertionError("invalid input accepted");}
  public static void main(String[] args)throws Exception {
    String prompt="  ' \" $HOME $(printf EXPANDED) `printf OOPS` ; %s -n \\ \nПривет 🍋\n";
    for(String provider:new String[]{"gemini","chatgpt"}){
      String command=cmd(provider,"owner_2","sample-model","low",prompt);
      check(command.indexOf('\n')<0,"must be one paste-safe line");
      String stub="python3(){ printf '%s\\n' \"$@\"; printf 'ENDARGS\\n'; cat; }; ";
      Process proc=new ProcessBuilder("/bin/sh","-eu","-c",stub+command).redirectErrorStream(true).start();
      byte[] actual=proc.getInputStream().readAllBytes();check(proc.waitFor()==0,"shell execution failed");
      String want="-m\nagentdesk\nfx\nsend\n--provider\n"+provider+"\n--profile\nowner_2\n--model\nsample-model\n--effort\nlow\n--allow-live\n--max-turns\n1\nENDARGS\n"+prompt;
      check(Arrays.equals(actual,want.getBytes(StandardCharsets.UTF_8)),"argv/stdin mismatch");
    }
    invalid("other","owner","abc","low","x");invalid("chatgpt","../foo","abc","low","x");invalid("chatgpt","owner","--bad","low","x");invalid("chatgpt","owner","abc","surprise","x");invalid("gemini","owner","abc","max","x");invalid("chatgpt","owner","abc","low"," \t\n");invalid("chatgpt","owner","abc","low","a"+(char)0+"b");invalid("chatgpt","owner","abc","low","a"+(char)0xd800);invalid("chatgpt","owner","abc","low","я".repeat(32769));
    check(!cmd("chatgpt","owner","abc","default","я".repeat(32768)).isEmpty(),"64 KiB boundary");
    System.out.println("FX command: 2 argv/stdin roundtrips and validation boundaries passed");
  }
}
