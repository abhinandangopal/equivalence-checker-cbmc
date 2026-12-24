int triangle(int v0_a, int v1_b, int v2_c)
{
  if (!(((0 >= v0_a) || (0 >= v1_b)) || (0 >= v2_c)))
  {
  }
  else
    return 0;
  if (!(((v2_c >= (v1_b + v0_a)) || (v1_b >= (v2_c + v0_a))) || (v0_a >= (v2_c + v1_b))))
  {
  }
  else
    return 0;
  if (!((v1_b == v0_a) && (v2_c == v1_b)))
  {
  }
  else
    return 3;
  if (!(((v1_b == v0_a) || (v2_c == v1_b)) || (v2_c == v0_a)))
  {
  }
  else
    return 2;
  return 1;
}


