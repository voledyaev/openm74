/* Replay RAM initialization, storage restore and bounded application startup in private memory.
 * @category openm74
 */
import ghidra.app.emulator.MemoryAccessFilter;
import ghidra.program.model.address.AddressSpace;
import ghidra.pcode.emulate.BreakCallBack;
import ghidra.pcode.pcoderaw.PcodeOpRaw;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;

public class CheckStorageInitializer extends CheckStorageOtherGroups {
 static final int FIELD = 0xe023e3;

 void copyRecord(ByteBuffer table, int destination) {
  int[] words = {6, destination & 0x3fff, destination >> 14, 0x2000, 0x301, 1};
  for (int word : words) table.putShort((short) word);
 }

 // Mirror the SFR value computed by the instruction into the decoder's named DPP.
 void syncPage(Run r, int at) {
  int page = switch (at) {
   case 0xc0221e, 0xc022ec, 0xc0235e, 0xc0236e -> 0;
   case 0xc0229a, 0xc022be, 0xc022c4, 0xc0230c, 0xc0232e, 0xc02334, 0xc02340, 0xc02354 -> 1;
   case 0xc022a6, 0xc022c8 -> 2;
   default -> -1;
  };
  if (page >= 0) {
   byte[] word = r.mem(0xfe00 + 2 * page, 2);
   r.cpu.writeRegister("DPP" + page, (word[0] & 255) | ((word[1] & 255) << 8));
  }
 }

 void replay(int control) throws Exception {
  try (Run r = new Run()) {
   r.put(0, new byte[65536]);
   r.put(FIELD, new byte[]{(byte) 0xa5, (byte) 0xa5});
   if (control != 0) {
    ByteBuffer table = ByteBuffer.allocate(28).order(ByteOrder.LITTLE_ENDIAN);
    table.putShort((short) 1);
    copyRecord(table, FIELD); // The skipped body looks like a real copy.
    copyRecord(table, control == 1 ? FIELD + 1 : FIELD);
    table.putShort((short) 0);
    r.put(0xc04000, table.array());
    r.put(0xc06000, new byte[]{0x5a});
   }
   r.cpu.registerCallOtherCallback("__nop", new BreakCallBack() {
    public boolean pcodeCallback(PcodeOpRaw op) { return true; }
   });
   r.pc(0xc0221a);
   r.cpu.enableMemoryWriteTracking(true);
   int skips = 0, copies = 0, stores = 0;
   while (r.pc() != 0xc022e8) {
    int at = (int) r.pc();
    require(at >= 0xc0221a && at < 0xc022e8 && r.steps < 30000, "initializer bounds");
    if (at == 0xc022e2) skips++;
    if (at == 0xc02294) copies++;
    if (at == 0xc022b2) stores++;
    require(r.step(), "unexpected return");
    syncPage(r, at);
   }
   boolean written = r.cpu.getTrackedMemoryWriteSet().contains(toAddr(FIELD));
   require(written == (control == 2), "unexpected field write, case " + control);
   require((r.mem(FIELD, 1)[0] & 255) == (written ? 0x5a : 0xa5), "field value");
   if (control == 0) {
    require(skips == 102 && copies == 131 && stores == 1809 && r.reg("r4") == 0xbba,
            "stock counts " + skips + "/" + copies + "/" + stores + "/" + r.reg("r4"));
   } else {
    require(skips == 1 && copies == 1 && stores == 1 && r.reg("r4") == 28, "control counts");
    require((r.mem(FIELD+1, 1)[0] & 255) == (control == 1 ? 0x5a : 0xa5), "neighbor");
   }
   if (control == 0) fillPass(r);
   println("INITIALIZER_CASE=" + control + "," + skips + "," + copies + "," + stores + "," + written);
  }
 }

 void fillPass(Run r) throws Exception {
  int[] records = new int[8];
  int stores = 0;
  r.pc(0xc022e8);
  while (r.pc() != 0xc02372) {
   int at = (int) r.pc();
   require(at >= 0xc022e8 && at < 0xc02372 && r.steps < 180000, "fill pass bounds");
   if (at == 0xc0235a) records[5]++;
   if (at == 0xc0233a) records[6]++;
   if (at == 0xc02300) records[7]++;
   if (at == 0xc02320 || at == 0xc0234c || at == 0xc02366) stores++;
   require(r.step(), "fill returned early");
   syncPage(r, at);
  }
  require(r.reg("r4") == 0x2d18, "fill terminator");
  require(!r.cpu.getTrackedMemoryWriteSet().contains(toAddr(FIELD)), "fill wrote field");
  require((r.mem(FIELD, 1)[0] & 255) == 0xa5, "field after fill");
  require(r.cpu.getTrackedMemoryWriteSet().contains(toAddr(0xe0237f)), "fill boundary");
  println("FILL_RESULT=" + records[5] + "," + records[6] + "," + records[7] + "," + stores);
 }

 class FieldAccess extends MemoryAccessFilter {
  int reads, writes, startupFlagReads;
  long instruction;
  boolean covers(AddressSpace space, long at, int size, long target) {
   return space.equals(currentProgram.getAddressFactory().getDefaultAddressSpace())
       && at <= target && target < at + size;
  }
  protected void processRead(AddressSpace space, long at, int size, byte[] bytes) {
   if (covers(space, at, size, FIELD)) reads++;
   if (covers(space, at, size, 0xe024ff)) startupFlagReads++;
  }
  protected void processWrite(AddressSpace space, long at, int size, byte[] bytes) {
   if (covers(space, at, size, FIELD)) {
    writes++;
    if(instruction!=0) println("FIELD_WRITE=" + Long.toHexString(instruction) + ","
        + Long.toHexString(at) + "," + size + "," + (bytes[(int)(FIELD-at)] & 255));
   }
  }
 }

 void accessControl(Run r) throws Exception {
  // The same-byte copy exercises both events even though the memory value stays the same.
  r.cpu.writeRegister("DPP1", FIELD >> 14);
  r.cpu.writeRegister("DPP2", FIELD >> 14);
  r.cpu.writeRegister("r1", 0x4000 | (FIELD & 0x3fff));
  r.cpu.writeRegister("r2", 0x8000 | (FIELD & 0x3fff));
  r.pc(0xc022b2);
  FieldAccess watch = new FieldAccess();
  r.cpu.getEmulator().addMemoryAccessFilter(watch);
  require(r.step(), "same-byte copy");
  watch.dispose();
  require(watch.reads == 1 && watch.writes == 1, "field access control");
 }

 // Fold the first bytes of a verified stock ROM-only checksum loop. The last
 // iteration executes normally, preserving its register, flag and call effects.
 void foldSum(Run r, long pc) throws Exception {
  long page = r.reg("r13");
  require(page >= 0x300 && page <= 0x322 && r.reg("r12") == 0, "ROM sum entry");
  byte[] code = r.mem(pc, 16);
  String opcodes = java.util.HexFormat.of().formatHex(code);
  require(opcodes.startsWith("dc4d992cc0210081189046fc") && opcodes.endsWith("fdf8"),
          "unexpected byte sum loop at " + Long.toHexString(pc));
  int last = (code[12]&255) | ((code[13]&255)<<8);
  require(last < 0x4000, "ROM sum page boundary");
  long sum = r.reg("r8") | (r.reg("r9") << 16);
  for (byte b : r.mem(page << 14, last)) sum += b & 255;
  r.cpu.writeRegister("r8", sum & 65535);
  r.cpu.writeRegister("r9", (sum >> 16) & 65535);
  r.cpu.writeRegister("r12", last);
 }

 void afterRestore(Run r, int expected, boolean opposite, int statusBit, boolean callbacks) throws Exception {
  FieldAccess watch = new FieldAccess();
  r.cpu.getEmulator().addMemoryAccessFilter(watch);
  long limit = r.steps + 60000;
  r.pc(0xc0327e);
  while (r.pc() != 0xc038d2 && r.pc() != 0xc038d6) {
   long at = r.pc();
   require(r.steps < limit, "post-restore budget at " + Long.toHexString(at));
   if (at == 0xc0272c) { // SRVWDT; NOP; RETS. Only the hardware service is omitted.
    r.pc(0xc02732);
   }
   require(r.step(), "post-restore return");
  }
  watch.dispose();
  require((r.mem(FIELD,1)[0] & 255) == expected, "post-restore field value");
  require(watch.startupFlagReads >= 4, "startup flag read control");
  require(watch.reads == 0 && watch.writes == 0, "unexpected post-restore field access");
  println("POST_RESULT=" + expected + "," + watch.reads + "," + watch.writes + ","
          + Long.toHexString(r.pc()));
  require(r.pc() == 0xc038d2, "stock flag path");
  if (opposite) {
   r.put(0xe02466, new byte[]{(byte)(r.mem(0xe02466,1)[0] & 0xfe)});
   r.pc(0xc038c6);
   for (int i=0; i<3; i++) require(r.step(), "opposite RAM flag");
   require(r.pc() == 0xc038d6, "opposite SFR branch");
  }
  long first=r.pc();
  FieldAccess continuation = new FieldAccess();
  r.cpu.getEmulator().addMemoryAccessFilter(continuation);
  int pages=0;
  while (r.pc() != 0xc45154 && continuation.writes == 0) {
   long at=r.pc();
   continuation.instruction=at;
   if(at == 0xc03c04) println("INIT_PREDICATE="+expected+","+(r.mem(0xe02409,1)[0]&255)
          +","+(r.mem(0xfd72,1)[0]&1));
   require(r.steps < limit, "continuation budget at " + Long.toHexString(at));
   if (at == 0xc0272c) r.pc(0xc02732);
   if (at >= 0xc0cb40 && at <= 0xc0ceb4 && (at-0xc0cb40)%26 == 0 && r.reg("r12")==0) {
    foldSum(r, at);
    pages++;
   }
   require(r.step(), "unexpected continuation return");
  }
  continuation.dispose();
  if (r.pc() == 0xc45154) {
   require(r.page == 0x3ff && r.left == 1, "peripheral status page");
   require(java.util.HexFormat.of().formatHex(r.mem(0xc45154,8)).equals("f2fe0a3f9afe04b0"),
           "status word load and branch on bit 11");
  }
  println("LATER_RESULT="+Long.toHexString(first)+","+Long.toHexString(r.pc())+","+pages
          +","+continuation.reads+","+continuation.writes+","+(r.mem(FIELD,1)[0]&255));
  if (r.pc()==0xc45154) storageStatus(r, statusBit, callbacks);
 }

 void storageStatus(Run r, int statusBit, boolean callbacks) throws Exception {
  require(r.pc() == 0xc45154, "status test entry");
  require(r.dword(0xc610)==0 && r.dword(0xc618)==0, "initial callback configuration");
  if (callbacks) {
   // A separate counterfactual changes only these two pointers at the status decision.
   r.dword(0xc610, successCallback);
   r.dword(0xc618, errorCallback);
  }
  r.word(0xffff0a, statusBit << 11);
  FieldAccess watch = new FieldAccess();
  r.cpu.getEmulator().addMemoryAccessFilter(watch);
  int polls=0, reads=0, clear=0, set=0, successCalls=0, errorCalls=0;
  long budget=r.steps+350000;
  while(r.pc()!=0xc03dc4 && polls<3 && watch.writes==0 && watch.reads==0) {
   long at=r.pc();
   require(r.steps<budget, "status continuation budget at "+Long.toHexString(at));
   watch.instruction=at;
   if(at==successCallback) successCalls++;
   if(at==errorCallback) errorCalls++;
   if(at==0xc45154) reads++;
   if(at==0xc45164) clear++;
   if(at==0xc4515c) set++;
   if(at==0xc45d7a && r.reg("r4")==1) polls++;
   if(at==0xc0272c) r.pc(0xc02732);
   if(at==0xc4ffec) {
    long cb=(r.reg("r5")<<16)|r.reg("r4");
    require(cb==0xc45da0 || cb==0xc44a26 || cb==0xc44a7c, "unexpected callback");
    r.pc(cb);
    continue;
   }
   require(r.step(),"status continuation returned");
  }
  watch.dispose();
  require(polls==3 && r.pc()==0xc45d70 && (r.dword(0xc4e2)&65535)==1,
          "expected repeated status wait");
  require(java.util.HexFormat.of().formatHex(r.mem(0xc45d70,12))
          .equals("dac02c27dac4204a48412dfa")
      && java.util.HexFormat.of().formatHex(r.mem(0xc44a20,6)).equals("f2f4e2c4db00"),
          "wait loop and status getter");
  println("STATUS_RESULT="+statusBit+","+(callbacks?1:0)+","+reads+","+clear+","+set+","+polls+","
         + Long.toHexString(r.pc())+","+watch.reads+","+watch.writes+","+(r.mem(FIELD,1)[0]&255)
         +","+(r.dword(0xc4e2)&65535)+","+successCalls+","+errorCalls);
  afterEvent(r,statusBit,callbacks);
 }

 // Invoke the existing private-media completion model on the waiting RAM.
 // The interrupt frame is modeled by preserving foreground registers and return stack.
 void deliver(Run r, CheckStorageSequence.Drive drive, boolean ready) throws Exception {
  require(r.left==0, "foreground extension at event boundary");
  long foreground=r.pc();
  java.util.ArrayDeque<Long> stack=new java.util.ArrayDeque<>(r.returns);
  java.util.LinkedHashMap<String,Long> registers=new java.util.LinkedHashMap<>();
  for(int n=0;n<16;n++) registers.put("r"+n,r.reg("r"+n));
  registers.put("PSW",r.reg("PSW"));
  for(int n=0;n<4;n++) registers.put("DPP"+n,r.reg("DPP"+n));
  r.returns.clear();
  int flags=(int)r.dword(0xffff04)&65535;
  r.word(0xffff04, ready ? flags|0x8000 : flags&0x7fff);
  drive.invoke(0xc4554e);
  require(r.returns.isEmpty() && r.left==0, "worker return");
  for(var reg:registers.entrySet()) r.cpu.writeRegister(reg.getKey(),reg.getValue());
  r.returns.addAll(stack);
  r.pc(foreground);
 }

 void afterEvent(Run r, int bit, boolean callbacks) throws Exception {
  CheckStorageSequence sequence=new CheckStorageSequence();
  sequence.set(getState(),monitor,writer);
  CheckStorageSequence.Drive drive=sequence.new Drive(r);
  require(currentProgram.getMemory().getBytes(toAddr(0xcc0000),drive.flash)==drive.flash.length,
          "private stock storage fixture");
  require(r.pc()==0xc45d70 && (r.dword(0xc4e2)&65535)==1, "event test entry");
  FieldAccess watch=new FieldAccess();
  r.cpu.getEmulator().addMemoryAccessFilter(watch);
  java.util.List<String> updates=new java.util.ArrayList<>();
  MemoryAccessFilter capture=new MemoryAccessFilter() {
   protected void processRead(AddressSpace space,long at,int size,byte[] bytes) {}
   protected void processWrite(AddressSpace space,long at,int size,byte[] bytes) {
    if(space.equals(currentProgram.getAddressFactory().getDefaultAddressSpace()) && at==0xc4e2) {
     require(size==2, "common status store width");
     updates.add(Long.toHexString(r.pc())+"="+((bytes[0]&255)|((bytes[1]&255)<<8)));
    }
   }
  };
  r.cpu.getEmulator().addMemoryAccessFilter(capture);
  deliver(r,drive,false);
  require(updates.isEmpty() && (r.dword(0xc4e2)&65535)==1,"event bit clear control");
  int events=0;
  while((r.dword(0xc4e2)&65535)==1 && (r.dword(0xc614)&65535)==1 && events<8) {
   deliver(r,drive,true);
   events++;
  }
  int common=(int)r.dword(0xc4e2)&65535;
  require(events>0 && events<8,"worker completion budget");
  long limit=r.steps+1000;
  do {
   if(r.pc()==0xc0272c) r.pc(0xc02732);
   require(r.steps<limit && r.step(),"foreground continuation");
  } while(r.pc()!=0xc03dc4 && r.pc()!=0xc45d70);
  capture.dispose();
  watch.dispose();
  println("EVENT_RESULT="+bit+","+(callbacks?1:0)+","+events+","+common+","
         +Long.toHexString(r.pc())+","+watch.reads+","+watch.writes+","
         +(r.mem(FIELD,1)[0]&255)+","+String.join("/",updates));
 }

 void predicateControl(int marker, int flag) throws Exception {
  try (Run r = fixture(0)) {
   r.put(FIELD, new byte[]{(byte) 0xa5});
   r.put(0xe02409, new byte[]{(byte) marker});
   r.word(0xfd72, flag);
   r.pc(0xc03c00);
   FieldAccess watch = new FieldAccess();
   r.cpu.getEmulator().addMemoryAccessFilter(watch);
   while (r.pc()!=0xc03c2a && watch.writes==0) {
    require(r.steps<20000, "startup marker control budget");
    watch.instruction=r.pc();
    require(r.step(), "startup marker control returned");
   }
   watch.dispose();
   boolean clears = marker != 0x55 || flag != 0;
   require(r.pc()==(clears ? 0xc03f44 : 0xc03c2a)
       && watch.reads==0 && watch.writes==(clears?1:0)
       && (r.mem(FIELD,1)[0]&255)==(clears?0:165), "startup marker condition");
   println("GUARD_RESULT="+marker+","+flag+","+clears);
  }
 }

 void restoreField(boolean empty, boolean opposite, int statusBit, boolean callbacks) throws Exception {
  try (Run r = fixture(0)) {
   r.put(0xffff00, new byte[16]);
   r.put(0xc60c, new byte[]{1});
   if (empty) r.put(0xcc0000, new byte[65536]);
   r.put(FIELD, new byte[]{(byte) 0xa5});
   long[] boundaries = {0xc03266, 0xc0326c, 0xc03272, 0xc03278, 0xc0327e};
   StringBuilder values = new StringBuilder();
   for (int i = 1; i < boundaries.length; i++) {
    execute(r, boundaries[i - 1], boundaries[i]);
    int value = r.mem(FIELD, 1)[0] & 255;
    values.append(",").append(value);
   }
   println("RESTORE_RESULT=" + (empty ? "empty" : "stock") + values);
   afterRestore(r, empty ? 165 : 0, opposite, statusBit, callbacks);
  }
 }

 long successCallback, errorCallback;
 void callerBoundary(boolean busy) throws Exception {
  try (Run r=fixture(0)) {
   r.put(0x200000, new byte[0x200]);
   r.word(0x2001c4, busy ? 0x100 : 0);
   r.put(FIELD, new byte[]{(byte)0xa5});
   FieldAccess watch=new FieldAccess();
   r.cpu.getEmulator().addMemoryAccessFilter(watch);
   // Start at the statically known return site, in a separate RAM fixture.
   r.pc(0xc02456);
   int reads=0;
   while(r.pc()!=0xc0c22a && reads<3) {
    long at=r.pc();
    require(r.steps<40, "caller prefix budget");
    if(at==0xc0c222) reads++;
    if(at==0xc0c20e || at==0xc0c210) { // Two decoded NOP instructions.
     require(getInstructionAt(toAddr(at)).getMnemonicString().equalsIgnoreCase("nop"), "NOP");
     r.pc(at+2);
    } else require(r.step(), "caller prefix returned");
   }
   watch.dispose();
   require(watch.reads==0 && watch.writes==0 && (r.mem(FIELD,1)[0]&255)==0xa5,
           "caller prefix field");
   require(reads==(busy?3:1) && r.pc()==(busy?0xc0c226:0xc0c22a), "caller peripheral wait");
   println("CALLER_RESULT="+(busy?1:0)+","+reads+","+Long.toHexString(r.pc()));
  }
 }

 void registrationControl() throws Exception {
  try (Run r=fixture(0)) {
   r.put(0xffff00, new byte[16]);
   r.pc(0xc0243e);
   while(r.pc()!=0xc02452) {
    require(r.steps<300 && r.step(), "registration fixture");
   }
   successCallback=r.dword(0xc610);
   errorCallback=r.dword(0xc618);
   require(successCallback==0xc44a26 && errorCallback==0xc44a7c, "callback pointers");
  }
 }

 public void run() throws Exception {
  String hash = currentProgram.getExecutableSHA256();
  require("166bbdd475930e5fc2f15035435505fc999e07d8a2d915595246f45fe0bff59b".equals(hash),
          "expected reviewed I444GI04");
  println("IMAGE_SHA256=" + hash);
  decode(0xc0221a, 0xc02374);
  for (int control = 0; control < 3; control++) replay(control);
  try (Run control = fixture(0)) { accessControl(control); }
  decode(0xc447fe, 0xc45590);
  decode(0xc0243e, 0xc02452);
  decode(0xc021b0,0xc021b4);
  decode(0xc4559a,0xc455fa);
  decode(0xc02452,0xc0245a);
  decode(0xc0c20a,0xc0c22a);
  require(getInstructionAt(toAddr(0xc021b0)).getFlows()[0].getOffset()==0xc4559a
      && getInstructionAt(toAddr(0xc455d0)).getFlows()[0].getOffset()==0xc4554a
      && getInstructionAt(toAddr(0xc455f8)).getMnemonicString().equalsIgnoreCase("reti"),
      "interrupt worker link");
  require(getInstructionAt(toAddr(0xc02452)).getFlows()[0].getOffset()==0xc02ee4
      && getInstructionAt(toAddr(0xc02452)).getFallThrough().getOffset()==0xc02456
      && getInstructionAt(toAddr(0xc02456)).getFlows()[0].getOffset()==0xc0c20a,
      "startup caller return");
  callerBoundary(false);
  callerBoundary(true);
  registrationControl();
  decode(0xc4b7c0, 0xc4b854);
  decode(0xc45054, 0xc45188);
  decode(0xc5ea16, 0xc5ea3c);
  decode(0xc455fa, 0xc45da4);
  decode(0xc08566, 0xc086f8);
  decode(0xc03266, 0xc03dc6);
  decode(0xc02dd2, 0xc02ee4);
  decode(0xc03dc6, 0xc03f90);
  decode(0xc0cb32, 0xc0ced2);
  decode(0xc3993e, 0xc39acc);
  decode(0xc0272c, 0xc02734);
  require(getInstructionAt(toAddr(0xc0272c)).getMnemonicString().equalsIgnoreCase("srvwdt")
      && getInstructionAt(toAddr(0xc02730)).getMnemonicString().equalsIgnoreCase("nop")
      && getInstructionAt(toAddr(0xc02732)).getMnemonicString().equalsIgnoreCase("rets"),
      "watchdog service boundary");
  decode(0xc4ffa2, 0xc4ffe4);
  for (int marker : new int[]{0, 0x55}) for (int flag : new int[]{0,1}) predicateControl(marker, flag);
  restoreField(false, false, 0, false);
  restoreField(true, false, 0, false);
  restoreField(true, true, 0, false);
  restoreField(false, false, 1, false);
  restoreField(false, false, 0, true);
  restoreField(false, false, 1, true);
 }
}
