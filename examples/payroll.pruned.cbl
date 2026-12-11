       IDENTIFICATION DIVISION.
       PROGRAM-ID. PAYROLL.
      * Weekly pay run.  Old fields from the 1994 layout are still here.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WS-EMPLOYEE.
      * cobprune: FILLER was WS-EMP-ID (unused)
          05 FILLER              PIC 9(6)      VALUE 104233.
          05 WS-EMP-NAME         PIC X(20)     VALUE "DIJKSTRA, E".
      * cobprune: FILLER was WS-EMP-DEPT (unused)
          05 FILLER              PIC X(4)      VALUE "R&D ".
          05 WS-EMP-STATUS       PIC X         VALUE "A".
             88 WS-ACTIVE                      VALUE "A".
      * cobprune: unused WS-ON-LEAVE
      *      88 WS-ON-LEAVE                    VALUE "L".
      * cobprune: unused WS-TERMINATED
      *      88 WS-TERMINATED                  VALUE "T".
          05 WS-EMP-HOURS        PIC 9(3)V9    VALUE 42.5.
          05 WS-EMP-RATE         PIC 9(3)V99   VALUE 61.25.
      * cobprune: FILLER was WS-EMP-FAX (unused)
          05 FILLER              PIC X(10)     VALUE SPACES.
       01 WS-PAY.
          05 WS-GROSS            PIC 9(6)V99   VALUE 0.
          05 WS-OVERTIME         PIC 9(6)V99   VALUE 0.
      * cobprune: FILLER was WS-PAY-OLD-BONUS (unused)
          05 FILLER              PIC 9(6)V99   VALUE 0.
      * cobprune: unused WS-PAY-ALT
      *01 WS-PAY-ALT REDEFINES WS-PAY.
      *   05 WS-PAY-RAW          PIC X(24).
      * cobprune: unused WS-TAX-TABLE
      *01 WS-TAX-TABLE.
      *   05 WS-TAX-ROW OCCURS 5 TIMES INDEXED BY WS-TAX-IX.
      *      10 WS-TAX-LIMIT     PIC 9(6).
      *      10 WS-TAX-RATE      PIC V999.
      * cobprune: unused WS-Y2K-FLAG
      *01 WS-Y2K-FLAG            PIC X         VALUE "N".
      * cobprune: unused WS-PAGE-NO
      *77 WS-PAGE-NO             PIC 9(3)      VALUE 1.
       77 WS-LINE-NO             PIC 9(3)      VALUE 0.
       01 WS-OUT-LINE.
          05 FILLER              PIC X(5)      VALUE "PAY: ".
          05 WS-OUT-NAME         PIC X(20).
          05 WS-OUT-AMOUNT       PIC ZZZ,ZZ9.99.
       PROCEDURE DIVISION.
       MAIN.
           IF WS-ACTIVE
               COMPUTE WS-GROSS = WS-EMP-HOURS * WS-EMP-RATE
               IF WS-EMP-HOURS > 40
                   COMPUTE WS-OVERTIME =
                       (WS-EMP-HOURS - 40) * WS-EMP-RATE / 2
                   ADD WS-OVERTIME TO WS-GROSS
               END-IF
           END-IF
           MOVE WS-EMP-NAME TO WS-OUT-NAME
           MOVE WS-GROSS TO WS-OUT-AMOUNT
           DISPLAY WS-OUT-LINE
           ADD 1 TO WS-LINE-NO
           DISPLAY "LINES: " WS-LINE-NO
           STOP RUN.
