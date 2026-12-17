"""Regression geometry for the field-ownership checks: a field placed over the neighbouring part, and the corrected positions."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest

import field_ownership as F
from kicad_gen import Sheet, rect


def raw(ref, kind, x, y, rot, rp, vp, value='200', hide=False, dnp=False):
    eff='(effects (font (size 1.27 1.27)))'
    hidden='(effects (font (size 1.27 1.27)) (hide yes))'
    return f'''(symbol (lib_id "TEST:{kind}") (at {x} {y} {rot}) (unit 1)
      (dnp {'yes' if dnp else 'no'})
      (property "Reference" "{ref}" (at {rp[0]} {rp[1]} {rot%180}) {eff})
      (property "Value" "{value}" (at {vp[0]} {vp[1]} {rot%180}) {hidden if hide else eff}))'''


def doc(*instances):
    # Standalone drawn geometry: intentionally independent of Sheet.std_lib().
    return '''(kicad_sch (lib_symbols
      (symbol "TEST:R" (symbol "R_0_1" (rectangle (start -2.54 -1.016) (end 2.54 1.016))))
      (symbol "TEST:C" (symbol "C_0_1"
        (polyline (pts (xy -0.762 -1.905) (xy -0.762 1.905)))
        (polyline (pts (xy 0.762 -1.905) (xy 0.762 1.905))))))
      ''' + '\n'.join(instances) + ')'


class FieldGeometryTests(unittest.TestCase):
    def test_local_fields_pass_all_quarter_turns(self):
        for rot in (0,90,180,270):
            with self.subTest(rot=rot):
                if rot%180:
                    rp,vp=(55,48.73),(55,51.27)
                else:
                    rp,vp=(50,44.7),(50,47.2)
                self.assertEqual([],F.audit_text(doc(raw('R1','R',50,50,rot,rp,vp)))['findings'])

    def test_field_displaced_towards_neighbor(self):
        # R101's fields sit far to its left, nearer to R102's body than to its own.
        text=doc(raw('R101','R',137.16,144.78,0,(120.65,142.23),(120.65,139.69),'348'),
                 raw('R102','R',127,149.86,0,(127,142.87),(127,140.33)))
        findings=F.audit_text(text)['findings']
        self.assertTrue(any(f['rule']=='field_nearer_other' and f['ref']=='R101' and f['other']=='R102' for f in findings))
        self.assertTrue(any(f['rule']=='field_too_far' and f['ref']=='R101' for f in findings))

    def test_capacitor_field_too_far_near_dnp_neighbor(self):
        text=doc(raw('C101','C',80.01,92.71,90,(87.63,84.51),(87.63,87.01),'6.2p'),
                 raw('C102','C',87.63,92.71,90,(92.71,91.44),(92.71,93.98),'DNP',dnp=True))
        self.assertTrue(any(f['ref']=='C101' and f['rule']=='field_too_far' for f in F.audit_text(text)['findings']))

    def test_local_reposition_clears_capacitor_fields(self):
        text=doc(raw('C101','C',70,50,90,(75.5,48.73),(75.5,51.27),'6.2p'),
                 raw('C102','C',87.63,50,90,(93.13,48.73),(93.13,51.27),'DNP',dnp=True))
        self.assertEqual([],F.audit_text(text)['findings'])

    def test_hidden_field_is_not_visible_geometry(self):
        text=doc(raw('R1','R',50,50,0,(50,47.2),(10,10),hide=True))
        self.assertEqual([],F.audit_text(text)['findings'])

    def test_overlap_independent_of_instance_order(self):
        a=raw('R1','R',50,50,0,(50,44.7),(50,47.2))
        b=raw('R2','R',80,50,0,(50,44.7),(80,47.2))
        for order in ((a,b),(b,a)):
            self.assertTrue(any(f['rule']=='field_overlap' for f in F.audit_text(doc(*order))['findings']))

    def test_uncalibrated_geometry_is_not_silent_pass(self):
        text=doc(raw('R1','R',50,50,0,(50,44.7),(50,47.2))).replace('(unit 1)','(unit 1) (mirror x)')
        with self.assertRaises(ValueError):
            F.audit_text(text)

    def test_invalid_input_is_not_empty_pass(self):
        for text in ('(kicad_sch','(foo)','(kicad_sch))'):
            with self.assertRaises(ValueError):
                F.audit_text(text)

    def test_finalize_counts_explicit_remote_fields(self):
        sh=Sheet('test','test'); sh.std_lib()
        sh.place('R','R1','200',50,50,text=(20,-3,20,-5.5))
        with tempfile.TemporaryDirectory() as tmp,contextlib.redirect_stdout(io.StringIO()):
            bad,_=sh.finalize(tmp,'test')
            self.assertGreater(bad,0)
            self.assertTrue(any(f['rule']=='field_too_far' for f in sh.field_geometry_findings))

    def test_no_room_is_failure_not_successful_distant_fallback(self):
        sh=Sheet('test','test'); sh.std_lib()
        sh.place('R','R1','200',50,50)
        sh.obstacles.append((35,35,65,65))
        with tempfile.TemporaryDirectory() as tmp,contextlib.redirect_stdout(io.StringIO()):
            bad,warnings=sh.finalize(tmp,'test')
        self.assertGreater(bad,0)
        self.assertTrue(any(w.startswith('[元件文字落位失败]') for w in warnings))

    def test_visible_pin_number_is_not_free_field_space(self):
        # Body edge x=60; pin 12 center x=61.905, number above y=50.
        sh=Sheet('test','test'); sh.std_lib()
        sh.add_symbol('IC',[rect(-10,-10,10,10)],
                      [('input',12,'A',13.81,0,180,3.81)],body=(10,10),show_pin_numbers=True)
        sh.place('IC','U1','part',50,50,text=(11.905,-1.1,0,-13))
        with tempfile.TemporaryDirectory() as tmp,contextlib.redirect_stdout(io.StringIO()):
            sh.finalize(tmp,'test')
            self.assertTrue(any(f['rule']=='field_over_pin_number' and f['pin']=='12' for f in sh.field_geometry_findings))

    def test_number_box_rotation_and_hidden_numbers(self):
        lib=F.parse('''(symbol "IC" (symbol "IC_1_1"
          (pin input line (at 13.81 0 180) (length 3.81)
          (number "12" (effects (font (size 1.27 1.27)))))))''')
        for rot in (0,90,180,270):
            box=F.pin_number_boxes(lib,1,50,50,rot)[0]['box']
            if rot%180:
                self.assertAlmostEqual(box[2]-box[0],1.7)
            else:
                self.assertAlmostEqual(box[3]-box[1],1.7)
        lib.append(['pin_numbers','hide'])
        self.assertEqual([],F.pin_number_boxes(lib,1,50,50,0))

    def test_no_connect_marker_is_protected(self):
        t=doc(raw('R1','R',50,50,0,(50,44.7),(50,47.2)))
        t=t[:-1]+'(no_connect (at 50 44.7)))'
        self.assertTrue(any(f['rule']=='field_over_no_connect' for f in F.audit_text(t)['findings']))

    def test_dense_rows_place_fields_locally_after_all_wires(self):
        sh=Sheet('test','test'); sh.std_lib()
        for i in range(4):
            ref=f'R{i+1}'; y=50+7.62*i
            sh.place('R',ref,'33R',60,y)
            sh.w((45,y),sh.P(ref,'1')); sh.w(sh.P(ref,'2'),(75,y))
        with tempfile.TemporaryDirectory() as tmp,contextlib.redirect_stdout(io.StringIO()):
            bad,warnings=sh.finalize(tmp,'test')
            self.assertEqual(0,bad,(warnings,sh.field_geometry_findings))

    def test_array_fields_clear_visible_pins_and_neighbors(self):
        sh=Sheet('test','test'); sh.std_lib()
        pins=[('passive',i+1,'~',-5.08,y,0,2.54) for i,y in enumerate((7.62,2.54,-2.54,-7.62))]
        sh.add_symbol('RN',[rect(-2.54,-10.16,2.54,10.16)],pins,body=(2.54,10.16),show_pin_numbers=True)
        for i in range(3):
            ref=f'RN10{i+1}'; sh.place('RN',ref,'0R×4',60,50+20.32*i)
            for pin in range(1,5):
                p=sh.P(ref,pin); sh.w((45,p[1]),p)
        with tempfile.TemporaryDirectory() as tmp,contextlib.redirect_stdout(io.StringIO()):
            bad,warnings=sh.finalize(tmp,'test')
            self.assertEqual(0,bad,(warnings,sh.field_geometry_findings))


if __name__=='__main__':
    unittest.main()
