int clamp(int v2_x, int v1_l, int v0_h)
{
  if (!(v0_h < v1_l))
  {
  }
  else
    return v1_l;
  if (!(v1_l > v2_x))
  {
  }
  else
    return v1_l;
  if (!(v0_h < v2_x))
  {
  }
  else
    return v0_h;
  return v2_x;
}


