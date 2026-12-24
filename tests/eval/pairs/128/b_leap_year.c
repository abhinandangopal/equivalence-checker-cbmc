int leap_year(int y)
{
  if (!((y % 400) == 0))
  {
  }
  else
    return 1;
  if (!((y % 100) == 0))
  {
  }
  else
    return 0;
  if (!((y % 4) == 0))
  {
  }
  else
    return 1;
  return 0;
}


