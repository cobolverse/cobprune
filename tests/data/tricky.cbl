       IDENTIFICATION DIVISION.
       PROGRAM-ID. TRICKY.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT OUT-FILE ASSIGN TO "TRICKY.DAT"
               FILE STATUS IS WS-FS.
       DATA DIVISION.
       FILE SECTION.
       FD OUT-FILE.
       01 OUT-REC.
          05 OUT-KEY          PIC X(4).
          05 OUT-UNUSED       PIC X(6).
       WORKING-STORAGE SECTION.
       01 WS-FS               PIC XX.
       01 WS-DEAD             PIC 9(4) VALUE 7.
       77 WS-DEAD-77          PIC X(3) VALUE "ABC".
       78 WS-DEAD-78          VALUE 12.
       78 WS-MAX              VALUE 5.
       01 WS-COUNT            PIC 9 VALUE 3.
          88 WS-COUNT-ZERO    VALUE 0.
          88 WS-COUNT-THREE   VALUE 3.
       01 WS-REC.
          05 WS-A             PIC X(3) VALUE "AAA".
          05 WS-B             PIC X(4) VALUE "BBBB".
          05 X                PIC 9 VALUE 1.
          05 WS-SUB.
             10 WS-SUB-1      PIC X VALUE "1".
                88 WS-SUB-1-ON VALUE "Y".
             10 WS-SUB-2      PIC X VALUE "2".
          05 WS-C             PIC 9(3) VALUE 42.
       01 WS-WHOLE.
          05 WS-W1            PIC X(2) VALUE "W1".
          05 WS-W2            PIC X(2) VALUE "W2".
       01 WS-INIT.
          05 WS-I1            PIC 9(2) VALUE 11.
          05 WS-I2            PIC X(2) VALUE "I2".
       01 WS-BASE             PIC X(8) VALUE "BASEBASE".
       01 WS-OVER REDEFINES WS-BASE.
          05 WS-OVER-1        PIC X(4).
          05 WS-OVER-2        PIC X(4).
       01 WS-LONE             PIC X(4) VALUE "LONE".
       01 WS-LONE-R REDEFINES WS-LONE PIC 9(4).
       01 WS-PAIR.
          05 WS-P1            PIC X(2) VALUE "P1".
          05 WS-P2 REDEFINES WS-P1 PIC 99.
          05 WS-P3            PIC X(2) VALUE "P3".
       66 WS-REN RENAMES WS-P1 THRU WS-P3.
       01 WS-ODO-N            PIC 9 VALUE 2.
       01 WS-ODO-T.
          05 WS-ODO-E         PIC X OCCURS 1 TO 5
                              DEPENDING ON WS-ODO-N.
       01 WS-TAB.
          05 WS-TAB-E         PIC 9 OCCURS 3 INDEXED BY TAB-IX.
       01 WS-CHAIN-A          PIC 9 VALUE 4.
       01 WS-CHAIN-B.
          05 WS-CHAIN-B1      PIC X OCCURS 1 TO 9
                              DEPENDING ON WS-CHAIN-A.
       01 WS-EXT              PIC X(4) EXTERNAL.
       01 WS-ONE PIC X. 01 WS-TWO PIC X.
       PROCEDURE DIVISION.
           DISPLAY WS-A " " WS-C " " WS-SUB-2
           IF WS-COUNT-THREE DISPLAY "THREE" END-IF
           DISPLAY WS-WHOLE
           INITIALIZE WS-INIT
           DISPLAY WS-I1 "/" WS-I2 "/"
           DISPLAY WS-OVER-2
           DISPLAY WS-P3 " " WS-ODO-E(1)
           SET TAB-IX TO 2
           DISPLAY WS-TAB-E(TAB-IX) WS-MAX
           DISPLAY WS-ONE "|"
           OPEN OUTPUT OUT-FILE
           MOVE "KEY1" TO OUT-KEY
           WRITE OUT-REC
           CLOSE OUT-FILE
           DISPLAY WS-FS
           STOP RUN.
